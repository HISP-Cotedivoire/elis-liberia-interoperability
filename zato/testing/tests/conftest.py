""" Runs the services against a real PostgreSQL (ELIS_TEST_DB_PORT, see scripts/run-tests.sh) and simulated REST peers.
"""
import configparser
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pg8000.native
import pytest
import zato_testing  # noqa: F401 (makes `zato.server.service` importable)

ROOT = Path(__file__).parents[3]

class Conn:
    """ The part of Zato's SQL connection the store uses.
    """
    def __init__(self):
        self.db = pg8000.native.Connection('postgres', host=os.environ.get('ELIS_TEST_DB_HOST', '127.0.0.1'),
            port=int(os.environ['ELIS_TEST_DB_PORT']), password='test', database='postgres')

    def execute(self, sql, params=None):
        rows = self.db.run(sql, **(params or {})) or []
        return [dict(zip([c['name'] for c in self.db.columns or []], row)) for row in rows]

class Table(dict):
    """ A config table, with the lookup Zato gives to services.
    """
    def translate(self, source, code, target):
        pivot = self[source].get(code)
        found = [key for key, value in self[target].items() if value == pivot] if pivot else []
        assert len(found) < 2, 'ambiguous'
        return found[0] if found else None

def load_tables():
    out = {}
    for path in (ROOT / 'zato/config/user-conf').glob('*.ini'):
        parser = configparser.ConfigParser(delimiters='=')
        parser.optionxform = str
        parser.read(path)
        out[path.stem] = Table({name: {key: {'True': True, 'False': False}.get(value, value)
            for key, value in parser[name].items()} for name in parser.sections()})
    return SimpleNamespace(**out)

class Answer:
    def __init__(self, data=None, status_code=200):
        self.data, self.status_code = data, status_code

class Peer:
    """ An outgoing REST connection: records the calls, answers with the function set in `rest[name]`.
    """
    def __init__(self, name, layer):
        self.name, self.layer = name, layer

    def call(self, method, body, params):
        self.layer.calls.append((self.name, method, body, params))
        answer = self.layer.rest[self.name]
        if callable(answer):
            answer = answer(body, params)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, params=None, headers=None):
        return self.call('GET', None, params)

    def post(self, body, params=None, headers=None):
        return self.call('POST', body, params)

    def put(self, body, params=None, headers=None):
        return self.call('PUT', body, params)

class Layer:
    def __init__(self, conn):
        self.conn, self.config, self.rest, self.calls = conn, load_tables(), {}, []

    def run(self, name, **data):
        from elis import admin, aggregate, meta
        services = {getattr(item, 'name', None): item for module in (admin, aggregate, meta)
            for item in vars(module).values() if isinstance(item, type)}
        service = services[name]()
        service.config = self.config
        service.logger = logging.getLogger(name)
        service.out = SimpleNamespace(sql={'elis': self.conn})
        service.rest = {key: Peer(key, self) for key in self.rest}
        service.request = SimpleNamespace(input=SimpleNamespace(**data))
        service.response = SimpleNamespace(payload=None, status_code=200)
        service.invoke = lambda other, payload=None: self.run(other, **(payload or {})).payload
        service.handle()
        return service.response

    def rows(self, sql='SELECT * FROM exchange ORDER BY created_at, version'):
        return self.conn.execute(sql)

    def sent(self, name, method='POST'):
        return [(body, params) for peer, verb, body, params in self.calls if (peer, verb) == (name, method)]

@pytest.fixture(scope='session')
def conn():
    out = Conn()
    out.execute('DROP SCHEMA public CASCADE')
    out.execute('CREATE SCHEMA public')
    for statement in (ROOT / 'db/init/elis.sql').read_text().split(';\n'):
        if statement.strip():
            out.execute(statement)
    return out

@pytest.fixture
def layer(conn):
    conn.execute('TRUNCATE exchange, org_unit, dataset, sync_run')
    return Layer(conn)

def load_json(name):
    return json.loads((ROOT / 'contracts/examples' / name).read_text())
