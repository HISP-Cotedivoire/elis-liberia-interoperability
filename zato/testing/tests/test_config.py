""" The configuration files agree with each other, before anybody starts Zato.
"""
import yaml
from conftest import ROOT, load_json, load_tables

ELMIS = 'open-msupply', 'openlmis3', 'openlmis2', 'msupply-legacy', 'none'

def test_enmasse_names_the_services_and_connections_the_code_uses():
    enmasse = yaml.safe_load((ROOT / 'zato/config/enmasse/enmasse.yaml').read_text())
    code = ''.join(path.read_text() for path in (ROOT / 'zato/impl/src/elis').glob('*.py'))
    for item in enmasse['channel_rest'] + enmasse['scheduler']:
        assert f"name = '{item['service']}'" in code, item['service']
    for item in enmasse['outgoing_rest']:
        assert f"'{item['name']}'" in code, item['name']
    security = {item['name'] for item in enmasse['security']}
    assert all(item['security'] in security for item in enmasse['channel_rest'] + enmasse['outgoing_rest'])

def test_every_job_is_active():
    enmasse = yaml.safe_load((ROOT / 'zato/config/enmasse/enmasse.yaml').read_text())
    assert all(item.get('is_active') is True for item in enmasse['scheduler'])

def test_every_variable_of_enmasse_is_given_by_compose():
    enmasse = (ROOT / 'zato/config/enmasse/enmasse.yaml').read_text()
    compose = yaml.safe_load((ROOT / 'docker-compose.yml').read_text())['services']['zato']['environment']
    names = {word.split('.', 1)[1] for word in enmasse.split() if word.startswith('Zato_Enmasse_Env.')}
    assert names and names <= set(compose)

def test_tables():
    tables = load_tables()
    for site, settings in tables.sites.items():
        assert settings['mode'] in ('manual', 'automatic') and settings['elmis'] in ELMIS
        assert tables.facilities.translate('BIKA', site, 'DHIS2'), site
    assert set(tables.datasets) == set(tables.indicators)
    for section in list(tables.facilities.values()) + list(tables.indicators.values()):
        assert len(set(section.values())) == len(section)

def test_example_report_is_fully_mapped():
    from elis import rules
    report, tables = load_json('report.json'), load_tables()
    assert not rules.report_problems(report)
    assert {rules.indicator_key(item) for item in report['values']} == set(tables.indicators[report['dataset']])
