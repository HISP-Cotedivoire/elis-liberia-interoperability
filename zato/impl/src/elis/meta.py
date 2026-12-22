# -*- coding: utf-8 -*-
""" Flow F1: facilities and dataset structure, DHIS2 to the layer and to Bika.
"""

# Zato
from zato.server.service import Service

# eLIS
from elis import rules, store

DATASET_FIELDS = ('id,code,name,periodType,organisationUnits[id],'
    'dataSetElements[categoryCombo[categoryOptionCombos[id,code,name]],'
    'dataElement[id,code,name,categoryCombo[categoryOptionCombos[id,code,name]]]]')

class MetadataSync(Service):
    """ Refreshes the copy of the DHIS2 metadata, checks the mappings against it and gives each Bika site its settings.
    When DHIS2 does not answer, the last copy stays in use.
    """
    name = 'elis.meta.sync'

    def handle(self):
        conn = self.out.sql['elis']
        try:
            problems = self.sync_org_units(conn) + self.sync_datasets(conn)
            is_ok = True
        except Exception as e:
            self.logger.warning('F1: DHIS2 metadata not refreshed: %s', e)
            problems, is_ok = [f'DHIS2 metadata not refreshed: {e}'], False

        if is_ok:
            problems += self.send_config(conn)

        for problem in problems:
            self.logger.warning('F1: %s', problem)
        store.save_sync(conn, 'F1', is_ok, problems)
        self.response.payload = {'is_ok': is_ok, 'problems': problems}

    def get(self, name, params):
        response = self.rest[name].get(params=params)
        if response.status_code != 200:
            raise Exception(f'{name}: HTTP {response.status_code}')
        return response.data

    def sync_org_units(self, conn):
        data = self.get('dhis2.org-units', {
            'fields': 'id,code,name,level,path,closedDate,parent[id]', 'paging': 'false'})
        units = {}
        for item in data['organisationUnits']:
            if not item.get('code'):
                continue
            units[item['code']] = {
                'code': item['code'], 'uid': item['id'], 'name': item['name'],
                'parent_uid': (item.get('parent') or {}).get('id'), 'level': item.get('level'),
                'path': item.get('path'), 'closed_date': item.get('closedDate'),
            }

        # An empty answer is a matter of access rights, not a country without facilities
        if not units:
            raise Exception('no org unit with a code is visible to the integration user')

        store.save_org_units(conn, list(units.values()))
        return []

    def sync_datasets(self, conn):
        problems = []
        for name, settings in self.config.datasets.items():
            code = str(settings['dhis2_code'])
            data = self.get('dhis2.data-sets', {'filter': f'code:eq:{code}', 'fields': DATASET_FIELDS, 'paging': 'false'})
            found = data['dataSets']
            new = rules.dataset_from_dhis2(found[0]) if found else None
            if new:
                old = store.dataset(conn, code)
                if old:
                    problems += rules.dataset_changes(old, new)
                if new['period_type'] != settings['period_type']:
                    problems.append(f'{code}: period type is {new["period_type"]} in DHIS2, '
                        f'{settings["period_type"]} in datasets.ini')
                store.save_dataset(conn, new)
            problems += rules.mapping_gaps(code, self.config.indicators[name], new)
        return problems

    def send_config(self, conn):
        """ Each site gets its org unit and the indicators DHIS2 expects from it.
        """
        problems = []
        for site, settings in self.config.sites.items():
            if not settings['active']:
                continue
            code = self.config.facilities.translate(source='BIKA', code=site, target='DHIS2')
            unit = store.org_unit(conn, code) if code else None
            if not unit:
                problems.append(f'{site}: no open DHIS2 org unit for this site (facilities.ini has `{code}`)')
                continue
            datasets = []
            for name, item in self.config.datasets.items():
                meta = store.dataset(conn, str(item['dhis2_code']))
                if not meta or unit['uid'] not in meta['org_units']:
                    problems.append(f'{site}: dataset {item["dhis2_code"]} is not assigned to {code} in DHIS2')
                    continue
                datasets.append({
                    'dataset': name, 'period_type': item['period_type'],
                    'indicators': list(self.config.indicators[name]),
                })
            config = {
                'org_unit': {'code': unit['code'], 'name': unit['name']},
                'mode': settings['mode'], 'datasets': datasets,
            }
            try:
                response = self.rest['bika.config'].put(config, {'site': site})
                if response.status_code >= 400:
                    problems.append(f'{site}: Bika refused its settings, HTTP {response.status_code}')
            except Exception as e:
                problems.append(f'{site}: Bika not reachable: {e}')
        return problems
