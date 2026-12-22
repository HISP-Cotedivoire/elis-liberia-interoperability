# -*- coding: utf-8 -*-
""" Rules of flows F1 and F2, in plain Python: no Zato, no network, no database.
"""

# stdlib
import re
from datetime import timedelta

# Waits before each new attempt after a transient failure (specification, 12.3)
RETRY_MINUTES = 1, 5, 15, 60, 240

PERIOD_FORMATS = {
    'Monthly': r'\d{4}(0[1-9]|1[0-2])',
    'Quarterly': r'\d{4}Q[1-4]',
    'Weekly': r'\d{4}W([1-9]|[1-4]\d|5[0-3])',
}

# ################################################################################################################################

class MappingError(Exception):
    """ The report cannot be translated: a code is missing or unknown. Needs a fix in config/user-conf or in Bika.
    """
    def __init__(self, problems):
        super().__init__('; '.join(problems))
        self.problems = problems

# ################################################################################################################################

def retry_wait(attempts):
    """ How long to wait after this many failed attempts, None when it is time to park the message.
    """
    if attempts > len(RETRY_MINUTES):
        return None
    return timedelta(minutes=RETRY_MINUTES[attempts - 1])

def classify_http(status_code):
    """ Error class of an HTTP status, None when the call succeeded. 409 is DHIS2's answer to a payload it disputes.
    """
    if status_code < 400:
        return None
    if status_code in (401, 403):
        return 'auth'
    if status_code in (408, 429) or status_code >= 500:
        return 'transient'
    return 'business'

# ################################################################################################################################

def report_problems(report):
    """ What is wrong with the structure of a report received from Bika, an empty list when nothing is.
    """
    problems = []
    for key in 'id', 'version', 'dataset', 'period', 'status', 'values':
        if report.get(key) in (None, ''):
            problems.append(f'report without `{key}`')
    if problems:
        return problems

    version = report['version']
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        problems.append(f'version `{version}` is not a positive integer')

    if not isinstance(report['values'], list) or not report['values']:
        return problems + ['report without values']

    seen = set()
    for item in report['values']:
        key = indicator_key(item)
        value = item.get('value')
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            problems.append(f'{key}: `{value}` is not a count')
        if key in seen:
            problems.append(f'{key}: given twice')
        seen.add(key)
    return problems

def indicator_key(item):
    """ Key of a value in indicators.ini: INDICATOR or INDICATOR/STRATUM.
    """
    indicator, stratum = item.get('indicator'), item.get('stratum')
    return f'{indicator}/{stratum}' if stratum else str(indicator)

# ################################################################################################################################

def map_report(report, dataset, indicators, org_unit, dataset_meta):
    """ Bika report to DHIS2 dataValueSet, everything by code.

    dataset       section of datasets.ini
    indicators    section of indicators.ini
    org_unit      {'code', 'uid'} from the last F1 run, or None
    dataset_meta  {'code', 'uid', 'org_units', 'elements'} from the last F1 run, or None
    """
    problems = report_problems(report)
    if problems:
        raise MappingError(problems)

    dhis2_code = str(dataset['dhis2_code'])

    if not org_unit:
        problems.append('site without a known DHIS2 org unit (facilities.ini, flow F1)')
    if not dataset_meta:
        problems.append(f'dataset {dhis2_code} is unknown in DHIS2 (datasets.ini, flow F1)')
    elif org_unit and org_unit['uid'] not in dataset_meta['org_units']:
        problems.append(f'dataset {dhis2_code} is not assigned to org unit {org_unit["code"]} in DHIS2')

    period_format = PERIOD_FORMATS.get(dataset['period_type'])
    if not period_format or not re.fullmatch(period_format, str(report['period'])):
        problems.append(f'period `{report["period"]}` is not a {dataset["period_type"]} period')

    data_values = []
    for item in report['values']:
        key = indicator_key(item)
        target = indicators.get(key)
        if not target:
            problems.append(f'{key}: no DHIS2 data element (indicators.ini)')
            continue
        element, _, combo = str(target).partition('/')
        combo = combo or 'default'
        if dataset_meta:
            known = dataset_meta['elements'].get(element)
            if not known:
                problems.append(f'{key}: data element {element} is not in dataset {dhis2_code}')
                continue
            if combo not in known['combos']:
                problems.append(f'{key}: {element} has no category option combo {combo}')
                continue
        data_values.append({'dataElement': element, 'categoryOptionCombo': combo, 'value': str(item['value'])})

    cells = [cell_of(item) for item in data_values]
    for cell in sorted({cell for cell in cells if cells.count(cell) > 1}):
        problems.append(f'{cell}: fed by several indicators')

    if problems:
        raise MappingError(problems)

    return {
        'dataSet': dhis2_code,
        'period': str(report['period']),
        'orgUnit': org_unit['code'],
        'dataValues': data_values,
    }

def cell_of(data_value):
    """ A DHIS2 cell within a dataset, period and org unit.
    """
    return f'{data_value["dataElement"]}/{data_value.get("categoryOptionCombo") or "default"}'

# ################################################################################################################################

def compare(new, current, last_sent):
    """ Compares what is about to be sent with what DHIS2 holds now.

    A value that differs from what eLIS itself sent last time was changed by somebody else: these are the differences
    a person reviews. Correcting eLIS's own earlier figure is not one of them.
    """
    now = {cell_of(item): str(item['value']) for item in current}
    before = {cell_of(item): str(item['value']) for item in last_sent}
    out = {'new': 0, 'unchanged': 0, 'corrected': 0, 'differences': [], 'no_longer_reported': []}

    cells = set()
    for item in new:
        cell, value = cell_of(item), str(item['value'])
        cells.add(cell)
        if cell not in now:
            out['new'] += 1
        elif now[cell] == value:
            out['unchanged'] += 1
        elif before.get(cell) == now[cell]:
            out['corrected'] += 1
        else:
            out['differences'].append({'cell': cell, 'dhis2': now[cell], 'elis': value})

    # DHIS2 keeps these: deleting values needs HMIS's agreement (specification, F2 Corrections)
    out['no_longer_reported'] = sorted(cell for cell in before if cell not in cells and cell in now)
    return out

def without_differences(data_value_set, review):
    """ The same dataValueSet, less the cells already filled by somebody else (overwrite = False).
    """
    skipped = {item['cell'] for item in review['differences']}
    values = [item for item in data_value_set['dataValues'] if cell_of(item) not in skipped]
    return dict(data_value_set, dataValues=values)

# ################################################################################################################################

def import_summary(data):
    """ The parts of a DHIS2 import summary that matter, whether it is wrapped in a web message or not.
    """
    data = data if isinstance(data, dict) else {}
    summary = data.get('response') if isinstance(data.get('response'), dict) else data
    count = summary.get('importCount') or {}
    conflicts = []
    for item in summary.get('conflicts') or []:
        conflicts.append(' '.join(str(item[key]) for key in ('object', 'value') if item.get(key)))
    return {
        'status': summary.get('status') or data.get('status') or 'ERROR',
        'accepted': (count.get('imported') or 0) + (count.get('updated') or 0),
        'ignored': count.get('ignored') or 0,
        'conflicts': conflicts,
        'description': summary.get('description') or data.get('message') or '',
    }

def is_rejected(summary):
    """ True when DHIS2 took nothing because of an error.
    """
    if summary['status'] == 'ERROR':
        return True
    return bool(summary['conflicts']) and not summary['accepted']

def needs_confirmation(mode, confirmed, review, reviewed):
    """ Whether the lab manager has to look at the dry run before the real import.

    reviewed is the dry run the manager confirmed: if DHIS2 has changed since then, they are asked again.
    """
    seen = 'differences', 'conflicts'
    if confirmed:
        return any(review[key] != (reviewed or {}).get(key, []) for key in seen)
    if mode == 'automatic':
        return any(review[key] for key in seen)
    return True

# ################################################################################################################################

def dataset_from_dhis2(item):
    """ A dataset as DHIS2 describes it, to a row of the `dataset` table. Elements and combos without a code are left out,
    the mapping goes by code. An element's combos follow the dataset's own category combo when it overrides the element's.
    """
    elements = {}
    for entry in item.get('dataSetElements', []):
        element = entry['dataElement']
        if not element.get('code'):
            continue
        category_combo = entry.get('categoryCombo') or element['categoryCombo']
        combos = {}
        for combo in category_combo['categoryOptionCombos']:
            code = combo.get('code') or ('default' if combo.get('name') == 'default' else None)
            if code:
                combos[code] = combo['id']
        elements[element['code']] = {'uid': element['id'], 'name': element['name'], 'combos': combos}
    return {
        'code': item['code'],
        'uid': item['id'],
        'name': item['name'],
        'period_type': item['periodType'],
        'org_units': sorted(unit['id'] for unit in item.get('organisationUnits', [])),
        'elements': elements,
    }

def dataset_changes(old, new):
    """ What changed in a dataset since the last run, as sentences for the support team.
    """
    code = new['code']
    out = []
    if old['period_type'] != new['period_type']:
        out.append(f'{code}: period type is now {new["period_type"]}, was {old["period_type"]}')
    for element, was in old['elements'].items():
        now = new['elements'].get(element)
        if not now:
            out.append(f'{code}: data element {element} removed')
            continue
        if now['name'] != was['name']:
            out.append(f'{code}: data element {element} renamed to `{now["name"]}`')
        for combo in sorted(set(was['combos']) - set(now['combos'])):
            out.append(f'{code}: {element} lost category option combo {combo}')
    return out

def mapping_gaps(dhis2_code, indicators, dataset_meta):
    """ Lines of indicators.ini that point to nothing in DHIS2.
    """
    if not dataset_meta:
        return [f'dataset {dhis2_code} not found in DHIS2, or not visible to the integration user']
    out = []
    for key, target in indicators.items():
        element, _, combo = str(target).partition('/')
        known = dataset_meta['elements'].get(element)
        if not known:
            out.append(f'{key}: data element {element} is not in dataset {dhis2_code}')
        elif (combo or 'default') not in known['combos']:
            out.append(f'{key}: {element} has no category option combo {combo or "default"}')
    return out
