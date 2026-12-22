#!/usr/bin/env python3
""" Prepares the local test DHIS2: two laboratories, the eLIS dataset, an integration user and its access token.

Repeatable: the objects have fixed ids. Works on localhost only, with DHIS2's well-known first-start account.
Prints the token on standard output, everything else on standard error.
"""
import base64
import json
import secrets
import sys
import time
import urllib.error
import urllib.request

URL = 'http://localhost:8085'
ADMIN = 'admin', 'district'

ROOT, COUNTY, JFK, DEMO = 'ElisOuRoot1', 'ElisOuCnty1', 'ElisOuJfk01', 'ElisOuDemo1'
POS, NEG = 'ElisOptPos1', 'ElisOptNeg1'
CATEGORY, COMBO, COC_POS, COC_NEG = 'ElisCatRes1', 'ElisCmbRes1', 'ElisCocPos1', 'ElisCocNeg1'
DATASET, ROLE, USER = 'ElisDsMnth1', 'ElisRoleIn1', 'ElisUserIn1'
ELEMENTS = {
    'ElisDeRdt01': ('ELIS_MAL_RDT', 'Malaria RDT tested', COMBO),
    'ElisDeMic01': ('ELIS_MAL_MICRO', 'Malaria microscopy tested', COMBO),
    'ElisDeHb001': ('ELIS_HB_TESTED', 'Haemoglobin tested', None),
    'ElisDeRej01': ('ELIS_SAMPLES_REJECTED', 'Samples rejected', None),
}

def log(*args):
    print(*args, file=sys.stderr, flush=True)

def call(method, path, body=None, login=ADMIN):
    request = urllib.request.Request(URL + path, method=method, data=None if body is None else json.dumps(body).encode())
    request.add_header('Content-Type', 'application/json')
    request.add_header('Authorization', 'Basic ' + base64.b64encode(':'.join(login).encode()).decode())
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b'{}')
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors='replace')
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, {'message': text[:300]}

def wait():
    log('Waiting for DHIS2 (a first start takes a few minutes)...')
    for _ in range(300):
        try:
            code, info = call('GET', '/api/system/info')
            if code == 200:
                return log('DHIS2', info['version'], 'is up')
        except (OSError, ValueError):
            pass
        time.sleep(2)
    sys.exit('DHIS2 did not start: docker compose logs dhis2')

def ref(*ids):
    return [{'id': item} for item in ids]

def unit(uid, code, name, parent=None):
    out = {'id': uid, 'code': code, 'name': name, 'shortName': name, 'openingDate': '2020-01-01'}
    return dict(out, parent={'id': parent}) if parent else out

def metadata(password):
    everyone = {'public': 'rwrw----', 'external': False, 'users': {}, 'userGroups': {}}
    return {
        'organisationUnits': [
            unit(ROOT, 'LR', 'Liberia (test)'), unit(COUNTY, 'LR-MO', 'Montserrado (test)', ROOT),
            unit(JFK, 'OU_LAB_JFK', 'JFK laboratory (test)', COUNTY), unit(DEMO, 'OU_LAB_DEMO', 'Demo laboratory (test)', COUNTY)],
        'categoryOptions': [
            {'id': POS, 'code': 'ELIS_OPT_POSITIVE', 'name': 'eLIS positive', 'shortName': 'eLIS positive', 'sharing': everyone},
            {'id': NEG, 'code': 'ELIS_OPT_NEGATIVE', 'name': 'eLIS negative', 'shortName': 'eLIS negative', 'sharing': everyone}],
        'categories': [{'id': CATEGORY, 'code': 'ELIS_RESULT', 'name': 'eLIS result', 'shortName': 'eLIS result',
            'dataDimensionType': 'DISAGGREGATION', 'categoryOptions': ref(POS, NEG)}],
        'categoryCombos': [{'id': COMBO, 'code': 'ELIS_RESULT', 'name': 'eLIS result', 'dataDimensionType': 'DISAGGREGATION',
            'skipTotal': False, 'categories': ref(CATEGORY)}],
        'categoryOptionCombos': [
            {'id': COC_POS, 'code': 'ELIS_POSITIVE', 'name': 'eLIS positive', 'categoryCombo': {'id': COMBO}, 'categoryOptions': ref(POS)},
            {'id': COC_NEG, 'code': 'ELIS_NEGATIVE', 'name': 'eLIS negative', 'categoryCombo': {'id': COMBO}, 'categoryOptions': ref(NEG)}],
        'dataElements': [dict({'id': uid, 'code': code, 'name': name, 'shortName': name, 'domainType': 'AGGREGATE',
            'valueType': 'INTEGER_ZERO_OR_POSITIVE', 'aggregationType': 'SUM', 'zeroIsSignificant': True},
            **({'categoryCombo': {'id': combo}} if combo else {})) for uid, (code, name, combo) in ELEMENTS.items()],
        'dataSets': [{'id': DATASET, 'code': 'ELIS_LAB_MONTHLY', 'name': 'eLIS laboratory monthly', 'shortName': 'eLIS lab monthly',
            'periodType': 'Monthly', 'sharing': everyone, 'organisationUnits': ref(JFK, DEMO),
            'dataSetElements': [{'dataSet': {'id': DATASET}, 'dataElement': {'id': uid}} for uid in ELEMENTS]}],
        'userRoles': [{'id': ROLE, 'name': 'eLIS integration',
            'authorities': ['F_DATAVALUE_ADD', 'F_EXPORT_DATA', 'F_IMPORT_DATA']}],
        'users': [{'id': USER, 'username': 'elis-integration', 'firstName': 'eLIS', 'surname': 'Integration',
            'password': password, 'userRoles': ref(ROLE), 'organisationUnits': ref(ROOT), 'dataViewOrganisationUnits': ref(ROOT)}],
    }

def send(data):
    code, out = call('POST', '/api/metadata?importStrategy=CREATE_AND_UPDATE&atomicMode=ALL', data)
    result = out.get('response', out)
    if code != 200 or result.get('status') != 'OK':
        messages = [error['message'] for kind in result.get('typeReports', [])
            for item in kind.get('objectReports', []) for error in item.get('errorReports', [])]
        sys.exit(f'Metadata refused, HTTP {code}: ' + ('; '.join(messages) or json.dumps(out)[:1500]))
    log('Test metadata:', result['stats'])

def main():
    wait()
    # A new password each time, kept nowhere: only the token is used afterwards
    password = 'Aa1!' + secrets.token_urlsafe(24)
    data = metadata(password)
    # DHIS2 2.40 refuses a new dataset sent together with its new data elements: it goes in a second import
    later = {key: data.pop(key) for key in ('dataSets', 'userRoles', 'users')}
    send(data)
    send(later)

    code, out = call('POST', '/api/apiToken', {}, ('elis-integration', password))
    if code not in (200, 201):
        sys.exit(f'No access token, HTTP {code}: {out.get("message")}')
    print(out['response']['key'])

if __name__ == '__main__':
    main()
