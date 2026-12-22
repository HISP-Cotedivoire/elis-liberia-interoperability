#!/usr/bin/env python3
""" End-to-end check of phase 1 on the developer stack (scripts/dev-up.sh): simulated Bika -> Zato -> DHIS2.
"""
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
ENV = dict(line.split('=', 1) for line in (ROOT / '.env').read_text().splitlines() if '=' in line and line[0] != '#')
ZATO, BIKA, DHIS2 = 'http://localhost:11223', 'http://localhost:8095', 'http://localhost:8085'
PERIOD = '202611'
UNITS = {'jfk': 'ElisOuJfk01', 'demo': 'ElisOuDemo1'}
# Runs share the exchange store: each one starts from a higher version
VERSION = int(time.time())

def call(method, url, body=None, auth=None):
    request = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
    request.add_header('Content-Type', 'application/json')
    if auth:
        request.add_header('Authorization', auth)
    try:
        with urllib.request.urlopen(request, timeout=150) as response:
            return response.status, json.loads(response.read() or b'{}')
    except urllib.error.HTTPError as e:
        text = e.read()
        try:
            return e.code, json.loads(text or b'{}')
        except ValueError:
            return e.code, {'text': text[:300].decode(errors='replace')}

def admin(method, path, body=None):
    login = base64.b64encode(f'elis-admin:{ENV["ADMIN_API_PASSWORD"]}'.encode()).decode()
    return call(method, f'{ZATO}/elis/v1/admin/{path}', body, f'Basic {login}')

def run(flow):
    code, out = admin('POST', 'run', {'flow': flow})
    check(f'{flow} runs', code == 200, f'HTTP {code} {out}')
    return out

def approve(site, version, **values):
    report = json.loads((ROOT / 'contracts/examples/report.json').read_text())
    report['version'] = version
    for item in report['values']:
        item['value'] = values.get(item['indicator'], item['value'])
    report['values'] += [{'indicator': key, 'value': value} for key, value in values.items()
        if key not in [item['indicator'] for item in report['values']]]
    call('POST', f'{BIKA}/_mock/{site}/reports', report)
    return report['id']

def bika(site):
    """ State of the site's report, and the last status it received.
    """
    data = call('GET', f'{BIKA}/_mock/state')[1][site]
    report = next(iter(data['reports'].values()))
    return report['status'], (data['log'] or [{}])[-1]

def dhis2(site):
    url = f'{DHIS2}/api/dataValueSets?dataSet=ElisDsMnth1&period={PERIOD}&orgUnit={UNITS[site]}&dataElementIdScheme=CODE'
    data = call('GET', url, auth=f'ApiToken {ENV["DHIS2_TOKEN"]}')[1]
    return {(item['dataElement'], item['categoryOptionCombo']): item['value'] for item in data.get('dataValues', [])}

def hb(site):
    return next((value for (element, _), value in dhis2(site).items() if element == 'ELIS_HB_TESTED'), None)

def docker(*args):
    subprocess.run(['docker', *args], check=True, stdout=subprocess.DEVNULL)

def check(what, passed, detail=''):
    print('  ok  ' if passed else ' FAIL ', what, '' if passed else f'-> {detail}', flush=True)
    if not passed:
        sys.exit(1)

def main():
    call('POST', f'{BIKA}/_mock/reset')
    number = VERSION % 1000 + 1

    print('F1: metadata')
    out = run('F1')
    check('no problem reported', out == {'is_ok': True, 'problems': []}, out)
    config = call('GET', f'{BIKA}/_mock/state')[1]['jfk']['config']
    check('Bika received its org unit', config['org_unit']['code'] == 'OU_LAB_JFK', config)

    print('F2: manual site')
    before = hb('jfk')
    report = approve('jfk', VERSION, HB_TESTED=number)
    run('F2')
    status, last = bika('jfk')
    check('the lab manager is asked to confirm', status == 'ready_to_commit', (status, last))
    check('nothing written in DHIS2 yet', hb('jfk') == before, hb('jfk'))
    call('POST', f'{BIKA}/_mock/jfk/reports/{report}/confirm')
    run('F2')
    status, last = bika('jfk')
    check('sent once confirmed', status == 'sent', (status, last))
    check('the values are in DHIS2', hb('jfk') == str(number) and len(dhis2('jfk')) == 6, dhis2('jfk'))
    check('the transaction id came back', last['correlation_id'] == last['transaction_id'], last)

    print('F2: automatic site, then a correction')
    approve('demo', VERSION, HB_TESTED=number)
    run('F2')
    check('sent without confirmation', bika('demo')[0] == 'sent', bika('demo'))
    approve('demo', VERSION + 1, HB_TESTED=number + 1)
    run('F2')
    check('the correction replaces the value', bika('demo')[0] == 'sent' and hb('demo') == str(number + 1), bika('demo'))

    print('Errors')
    approve('demo', VERSION + 2, UNKNOWN_TEST=1)
    run('F2')
    status, last = bika('demo')
    check('an unmapped code parks the report', status == 'parked' and 'UNKNOWN_TEST' in last['message'], (status, last))

    network, container = 'elis-interop_default', 'elis-interop-dhis2-1'
    print('  (DHIS2 is cut off, this takes a minute or two)', flush=True)
    docker('network', 'disconnect', network, container)
    try:
        approve('demo', VERSION + 3, HB_TESTED=number + 3)
        run('F2')
        status, last = bika('demo')
        check('DHIS2 unreachable: kept for a retry', status == 'retry', (status, last))
    finally:
        docker('network', 'connect', '--alias', 'dhis2', network, container)
    for _ in range(50):
        if bika('demo')[0] == 'sent':
            break
        time.sleep(3)
    check('the scheduler delivers it once DHIS2 is back', bika('demo')[0] == 'sent' and hb('demo') == str(number + 3), bika('demo'))

    code, out = admin('GET', 'status')
    check('operations status', code in (200, 503) and out['last_F1']['is_ok'], out)
    code, out = call('GET', f'{ZATO}/elis/v1/admin/status')
    check('the operations API needs a login', code == 401, code)
    print('Everything passed.')

if __name__ == '__main__':
    main()
