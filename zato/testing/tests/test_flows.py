from copy import deepcopy

import pytest
from conftest import Answer, load_json

OK = {'status': 'OK', 'response': {'status': 'SUCCESS', 'importCount': {'imported': 6, 'updated': 0, 'ignored': 0}}}

def dhis2_dataset(*without):
    pair = {'categoryOptionCombos': [{'id': 'p', 'code': 'ELIS_POSITIVE'}, {'id': 'n', 'code': 'ELIS_NEGATIVE'}]}
    single = {'categoryOptionCombos': [{'id': 'd', 'name': 'default'}]}
    elements = {'ELIS_MAL_RDT': pair, 'ELIS_MAL_MICRO': pair, 'ELIS_HB_TESTED': single, 'ELIS_SAMPLES_REJECTED': single}
    return {'id': 'ds1', 'code': 'ELIS_LAB_MONTHLY', 'name': 'Lab', 'periodType': 'Monthly',
        'organisationUnits': [{'id': 'ou1'}, {'id': 'ou2'}],
        'dataSetElements': [{'dataElement': {'id': code, 'code': code, 'name': code, 'categoryCombo': combo}}
            for code, combo in elements.items() if code not in without]}

@pytest.fixture
def ready(layer):
    """ F1 has run, `jfk` (manual) and `demo` (automatic) answer, DHIS2 is empty.
    """
    layer.reports = {'jfk': [], 'demo': []}
    layer.rest = {
        'dhis2.org-units': Answer({'organisationUnits': [
            {'id': 'ou1', 'code': 'OU_LAB_JFK', 'name': 'JFK'}, {'id': 'ou2', 'code': 'OU_LAB_DEMO', 'name': 'Demo'},
            {'id': 'ou3', 'name': 'no code'}]}),
        'dhis2.data-sets': Answer({'dataSets': [dhis2_dataset()]}),
        'dhis2.data-values': lambda body, params: Answer(OK if body else {}),
        'dhis2.completeness': Answer({}),
        'bika.config': Answer({}),
        'bika.report.status': Answer({}),
        'bika.reports': lambda body, params: Answer(
            {'reports': [r for r in layer.reports[params['site']] if r['status'] == params['status']]}),
    }
    assert layer.run('elis.meta.sync').payload == {'is_ok': True, 'problems': []}
    layer.calls.clear()
    return layer

def report(**changes):
    return dict(deepcopy(load_json('report.json')), **changes)

def imports(layer):
    return [params['dryRun'] for body, params in layer.sent('dhis2.data-values')]

def told(layer):
    return [body['status'] for body, params in layer.sent('bika.report.status')]

# ################################################################################################################################

def test_manual_site_waits_for_the_manager(ready):
    ready.reports['jfk'] = [report()]
    ready.run('elis.aggregate.collect')
    assert imports(ready) == ['true']
    assert told(ready) == ['ready_to_commit']

    # Collecting again changes nothing
    ready.run('elis.aggregate.collect')
    assert imports(ready) == ['true'] and len(ready.rows()) == 1

    ready.reports['jfk'] = [report(status='confirmed')]
    ready.run('elis.aggregate.collect')
    assert imports(ready) == ['true', 'true', 'false']
    assert told(ready) == ['ready_to_commit', 'sent']
    assert ready.rows()[0]['status'] == 'sent' and ready.rows()[0]['sent_at']

    ready.run('elis.aggregate.collect')
    assert len(imports(ready)) == 3 and len(told(ready)) == 2

def test_manager_is_asked_again_when_dhis2_changed_meanwhile(ready):
    ready.reports['jfk'] = [report()]
    ready.run('elis.aggregate.collect')
    typed = {'dataValues': [{'dataElement': 'ELIS_HB_TESTED', 'categoryOptionCombo': 'default', 'value': '1'}]}
    ready.rest['dhis2.data-values'] = lambda body, params: Answer(OK if body else typed)
    ready.reports['jfk'] = [report(status='confirmed')]
    ready.run('elis.aggregate.collect')
    assert told(ready) == ['ready_to_commit', 'ready_to_commit'] and 'false' not in imports(ready)

    ready.run('elis.aggregate.collect')
    assert told(ready)[-1] == 'sent'

def test_automatic_site(ready):
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    assert imports(ready) == ['true', 'false'] and told(ready) == ['sent']

def test_newer_version_replaces_the_waiting_one(ready):
    ready.reports['jfk'] = [report()]
    ready.run('elis.aggregate.collect')
    ready.reports['jfk'] = [report(version=2)]
    ready.run('elis.aggregate.collect')
    assert [(r['version'], r['status']) for r in ready.rows()] == [(1, 'superseded'), (2, 'ready')]
    ready.reports['jfk'] = [report(version=1)]
    ready.run('elis.aggregate.collect')
    assert ready.rows()[0]['status'] == 'superseded'

def test_correction_after_sending(ready):
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    held = {'dataValues': ready.sent('dhis2.data-values')[-1][0]['dataValues']}
    ready.rest['dhis2.data-values'] = lambda body, params: Answer(OK if body else held)
    changed = report(version=2)
    changed['values'][0]['value'] += 1
    ready.reports['demo'] = [changed]
    ready.run('elis.aggregate.collect')
    assert ready.rows()[1]['status'] == 'sent' and ready.rows()[1]['review']['corrected'] == 1

def test_outage_is_retried_then_parked_then_replayed(ready):
    answer = ready.rest['dhis2.data-values']
    ready.rest['dhis2.data-values'] = ConnectionError('refused')
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    row = ready.rows()[0]
    assert (row['status'], row['attempts']) == ('retry', 1) and row['next_attempt_at'] > row['updated_at']

    ready.run('elis.aggregate.retry')
    assert ready.rows()[0]['attempts'] == 1, 'not due yet'
    for _ in range(5):
        ready.conn.execute('UPDATE exchange SET next_attempt_at = now()')
        ready.run('elis.aggregate.retry')
    assert ready.rows()[0]['status'] == 'parked' and told(ready) == ['retry', 'parked']

    ready.conn.execute("UPDATE exchange SET updated_at = now() - interval '2 days'")
    assert ready.run('elis.admin.status').status_code == 503
    ready.rest['dhis2.data-values'] = answer
    assert ready.run('elis.admin.replay', id=None, error_class='transient').payload['replayed'] == [str(row['id'])]
    ready.run('elis.aggregate.retry')
    assert ready.rows()[0]['status'] == 'sent' and ready.rows()[0]['replays'] == 1
    assert ready.run('elis.admin.status').status_code == 200

def test_an_outage_costs_one_timeout_not_one_per_report(ready):
    ready.config.sites['jfk']['mode'] = 'automatic'
    answer = ready.rest['dhis2.data-values']
    ready.rest['dhis2.data-values'] = ConnectionError('refused')
    ready.reports.update(jfk=[report()], demo=[report()])
    ready.run('elis.aggregate.collect')
    assert len([call for call in ready.calls if call[0] == 'dhis2.data-values']) == 1
    ready.rest['dhis2.data-values'] = answer
    ready.conn.execute('UPDATE exchange SET next_attempt_at = now()')
    ready.run('elis.aggregate.retry')
    assert [row['status'] for row in ready.rows()] == ['sent', 'sent']

@pytest.mark.parametrize('code, status, error_class', [
    (503, 'retry', 'transient'), (401, 'parked', 'auth'), (400, 'failed', 'business')])
def test_http_errors(ready, code, status, error_class):
    ready.rest['dhis2.data-values'] = Answer({'message': 'x'}, code)
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    assert (ready.rows()[0]['status'], ready.rows()[0]['error_class']) == (status, error_class)

def test_rejected_by_the_dry_run(ready):
    refused = {'status': 'ERROR', 'response': {'status': 'ERROR', 'conflicts': [{'object': 'DE', 'value': 'not in dataset'}]}}
    ready.rest['dhis2.data-values'] = lambda body, params: Answer(refused, 409) if body else Answer({})
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    assert ready.rows()[0]['status'] == 'failed' and 'not in dataset' in ready.rows()[0]['message']
    assert imports(ready) == ['true']

def test_unknown_code_parks_the_report_and_sends_nothing(ready):
    bad = report()
    bad['values'].append({'indicator': 'UNKNOWN', 'value': 1})
    ready.reports['demo'] = [bad]
    ready.run('elis.aggregate.collect')
    assert ready.rows()[0]['error_class'] == 'mapping' and not imports(ready)
    assert 'UNKNOWN' in ready.sent('bika.report.status')[0][0]['message']

def test_one_site_down_does_not_stop_the_others(ready):
    ready.reports['demo'] = [report()]
    answer = ready.rest['bika.reports']
    ready.rest['bika.reports'] = lambda body, params: (
        ConnectionError('down') if params['site'] == 'jfk' else answer(body, params))
    out = ready.run('elis.aggregate.collect').payload
    assert out['collected'] == 1 and 'jfk' in out['problems'][0] and ready.rows()[0]['status'] == 'sent'

def test_status_is_repeated_until_bika_has_it(ready):
    ready.rest['bika.report.status'] = Answer({}, 500)
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    ready.rest['bika.report.status'] = Answer({})
    ready.run('elis.aggregate.retry')
    ready.run('elis.aggregate.retry')
    assert told(ready) == ['sent', 'sent'] and imports(ready) == ['true', 'false']

def test_without_overwrite_only_empty_cells_are_filled(ready):
    ready.config.datasets['LAB_MONTHLY']['overwrite'] = False
    typed = {'dataValues': [{'dataElement': 'ELIS_HB_TESTED', 'categoryOptionCombo': 'default', 'value': '1'}]}
    ready.rest['dhis2.data-values'] = lambda body, params: Answer(OK if body else typed)
    ready.reports['demo'] = [report()]
    ready.run('elis.aggregate.collect')
    ready.reports['demo'] = [report(status='confirmed')]
    ready.run('elis.aggregate.collect')
    assert ready.rows()[0]['status'] == 'sent_with_warnings'
    assert 'ELIS_HB_TESTED' not in [v['dataElement'] for v in ready.sent('dhis2.data-values')[-1][0]['dataValues']]

def test_a_message_in_progress_is_not_taken_twice(ready):
    from elis import store
    row = store.add_report(ready.conn, 'F2', 'demo', report())
    assert store.claim(ready.conn, row['id']) and not store.claim(ready.conn, row['id'])
    store.add_report(ready.conn, 'F2', 'demo', report(version=2))
    newer = ready.rows()[1]['id']
    assert not store.claim(ready.conn, str(newer)), 'the previous version is still in flight'
    store.finish(ready.conn, row['id'], 'retry', retry_minutes=1)
    assert ready.rows()[0]['status'] == 'superseded'
    assert store.claim(ready.conn, str(newer))

# ################################################################################################################################

def test_F1_reports_what_changed_and_keeps_the_copy_when_dhis2_is_down(ready):
    ready.rest['dhis2.data-sets'] = Answer({'dataSets': [dhis2_dataset('ELIS_HB_TESTED')]})
    problems = ready.run('elis.meta.sync').payload['problems']
    assert any('ELIS_HB_TESTED removed' in p for p in problems) and any('HB_TESTED: data element' in p for p in problems)

    ready.rest['dhis2.org-units'] = Answer({'organisationUnits': []})
    assert ready.run('elis.meta.sync').payload['is_ok'] is False
    assert len(ready.rows('SELECT * FROM org_unit')) == 2
    assert ready.run('elis.admin.status').status_code == 503

def test_F1_gives_each_site_its_settings(ready):
    ready.run('elis.meta.sync')
    body, params = ready.sent('bika.config', 'PUT')[0]
    assert params == {'site': 'jfk'} and body['org_unit']['code'] == 'OU_LAB_JFK'
    assert 'MAL_RDT_TESTED/POSITIVE' in body['datasets'][0]['indicators']

@pytest.mark.parametrize('data', [
    {'id': None, 'error_class': None}, {'id': 'x', 'error_class': None}, {'id': None, 'error_class': 'nope'}])
def test_replay_refuses_a_vague_request(layer, data):
    assert layer.run('elis.admin.replay', **data).status_code == 400
