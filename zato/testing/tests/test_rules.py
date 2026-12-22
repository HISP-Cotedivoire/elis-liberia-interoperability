import pytest
from elis import rules

DATASET = {'dhis2_code': 'DS', 'period_type': 'Monthly'}
UNIT = {'code': 'OU', 'uid': 'ou1'}
META = {'code': 'DS', 'uid': 'ds1', 'org_units': ['ou1'], 'elements': {
    'RDT': {'uid': 'a', 'name': 'RDT', 'combos': {'POS': 'p', 'NEG': 'n'}},
    'HB': {'uid': 'b', 'name': 'HB', 'combos': {'default': 'd'}},
}}
INDICATORS = {'MAL/POS': 'RDT/POS', 'MAL/NEG': 'RDT/NEG', 'HB': 'HB', 'TWIN': 'HB'}

def report(**changes):
    out = {'id': 'r1', 'version': 1, 'dataset': 'LAB', 'period': '202611', 'status': 'approved', 'values': [
        {'indicator': 'MAL', 'stratum': 'POS', 'value': 12}, {'indicator': 'HB', 'value': 0}]}
    out.update(changes)
    return out

def problems(rep, unit=UNIT, meta=META):
    with pytest.raises(rules.MappingError) as e:
        rules.map_report(rep, DATASET, INDICATORS, unit, meta)
    return str(e.value)

def test_map_report():
    out = rules.map_report(report(), DATASET, INDICATORS, UNIT, META)
    assert out == {'dataSet': 'DS', 'period': '202611', 'orgUnit': 'OU', 'dataValues': [
        {'dataElement': 'RDT', 'categoryOptionCombo': 'POS', 'value': '12'},
        {'dataElement': 'HB', 'categoryOptionCombo': 'default', 'value': '0'}]}

@pytest.mark.parametrize('values, expected', [
    ([{'indicator': 'NEW', 'value': 1}], 'NEW: no DHIS2 data element'),
    ([{'indicator': 'HB', 'value': -1}], 'not a count'),
    ([{'indicator': 'HB', 'value': '3'}], 'not a count'),
    ([{'indicator': 'HB', 'value': True}], 'not a count'),
    ([{'indicator': 'HB', 'value': 1}, {'indicator': 'HB', 'value': 1}], 'given twice'),
    ([{'indicator': 'HB', 'value': 1}, {'indicator': 'TWIN', 'value': 1}], 'fed by several'),
    ([], 'without'),
])
def test_bad_values_stop_the_whole_report(values, expected):
    assert expected in problems(report(values=values))

def test_context_problems():
    assert 'not a Monthly period' in problems(report(period='202613'))
    assert 'org unit' in problems(report(), unit=None)
    assert 'unknown in DHIS2' in problems(report(), meta=None)
    assert 'not assigned' in problems(report(), unit={'code': 'X', 'uid': 'x'})

def test_every_problem_is_listed_at_once():
    text = problems(report(period='x', values=[{'indicator': 'A', 'value': 1}, {'indicator': 'B', 'value': 1}]))
    assert 'A:' in text and 'B:' in text and 'period' in text

def value(element, number):
    return {'dataElement': element, 'categoryOptionCombo': 'default', 'value': str(number)}

def test_compare_tells_a_manual_change_from_our_own_correction():
    out = rules.compare(
        new=[value('A', 5), value('B', 5), value('C', 5), value('D', 5)],
        current=[value('A', 5), value('B', 4), value('C', 9), value('Z', 1)],
        last_sent=[value('B', 4), value('C', 4), value('Z', 1)])
    assert (out['new'], out['unchanged'], out['corrected']) == (1, 1, 1)
    assert out['differences'] == [{'cell': 'C/default', 'dhis2': '9', 'elis': '5'}]
    assert out['no_longer_reported'] == ['Z/default']

def test_confirmation():
    clean, dirty = {'differences': [], 'conflicts': []}, {'differences': ['x'], 'conflicts': []}
    assert rules.needs_confirmation('manual', False, clean, None)
    assert not rules.needs_confirmation('manual', True, dirty, dirty)
    assert rules.needs_confirmation('manual', True, dirty, clean)
    assert not rules.needs_confirmation('automatic', False, clean, None)
    assert rules.needs_confirmation('automatic', False, dirty, None)
    assert not rules.needs_confirmation('automatic', True, dirty, dirty)

def test_retry_schedule_and_error_classes():
    assert [rules.retry_wait(n).seconds // 60 for n in range(1, 6)] == [1, 5, 15, 60, 240]
    assert rules.retry_wait(6) is None
    assert [rules.classify_http(n) for n in (200, 401, 404, 409, 429, 503)] == [
        None, 'auth', 'business', 'business', 'transient', 'transient']

def test_import_summary():
    out = rules.import_summary({'status': 'WARNING', 'response': {'status': 'WARNING',
        'importCount': {'imported': 1, 'updated': 2, 'ignored': 1}, 'conflicts': [{'object': 'DE', 'value': 'bad'}]}})
    assert (out['accepted'], out['ignored'], out['conflicts']) == (3, 1, ['DE bad'])
    assert not rules.is_rejected(out)
    assert rules.is_rejected(rules.import_summary(None))
