""" Simulated Bika LIMS: the @@elis-interop endpoints of contracts/bika-interop.yaml, in memory, standard library only.

What a person does in Bika is played through /_mock, without authentication (local tests only):
    POST /_mock/{site}/reports               approve a report (body: the report)
    POST /_mock/{site}/reports/{id}/confirm  the lab manager confirms the dry run
    GET  /_mock/state                        everything the simulator holds
    POST /_mock/reset
"""
import base64
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SITES = 'jfk', 'demo'
LOGIN = 'Basic ' + base64.b64encode(f'{os.environ["BIKA_USER"]}:{os.environ["BIKA_PASSWORD"]}'.encode()).decode()

# Status received from Zato -> state of the report in Bika
STATES = 'ready_to_commit', 'retry', 'sent', 'sent_with_warnings', 'failed', 'parked'

state = {}

def reset():
    state.clear()
    state.update({site: {'config': None, 'reports': {}, 'log': []} for site in SITES})

class Handler(BaseHTTPRequestHandler):

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        length = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(length)) if length else {}
        except ValueError:
            return self.reply(400, {'error': 'invalid JSON'})
        url = urlsplit(self.path)
        if url.path.startswith('/_mock/'):
            return self.play(url.path, body)

        if self.headers.get('Authorization') != LOGIN:
            return self.reply(401, {'error': 'authentication required'})
        match = re.fullmatch(r'/([^/]+)/@@elis-interop/(.+)', url.path)
        if not match or match[1] not in state:
            return self.reply(404, {'error': 'not found'})
        site, path = state[match[1]], match[2]

        if (self.command, path) == ('PUT', 'config'):
            site['config'] = body
            return self.reply(200, {'ok': True})

        if (self.command, path) == ('GET', 'reports'):
            wanted = parse_qs(url.query).get('status', [''])[0]
            return self.reply(200, {'reports': [r for r in site['reports'].values() if r['status'] == wanted]})

        match = re.fullmatch(r'reports/([^/]+)/status', path)
        if self.command == 'POST' and match:
            report = site['reports'].get(match[1])
            if not report:
                return self.reply(404, {'error': 'no such report'})
            if body.get('status') not in STATES or not body.get('transaction_id'):
                return self.reply(400, {'error': 'status and transaction_id are required'})
            site['log'].append(dict(body, report_id=match[1], correlation_id=self.headers.get('X-Correlation-ID')))
            # A late status about an earlier version does not touch the newer one
            if body.get('version') == report['version']:
                report['status'] = body['status']
            return self.reply(200, {'ok': True})

        self.reply(404, {'error': 'not found'})

    def play(self, path, body):
        if path == '/_mock/state':
            return self.reply(200, state)
        if path == '/_mock/reset':
            reset()
            return self.reply(200, {'ok': True})
        match = re.fullmatch(r'/_mock/([^/]+)/reports(?:/([^/]+)/confirm)?', path)
        if self.command != 'POST' or not match or match[1] not in state:
            return self.reply(404, {'error': 'not found'})
        reports = state[match[1]]['reports']
        if match[2]:
            report = reports.get(match[2])
            if not report or report['status'] != 'ready_to_commit':
                return self.reply(409, {'error': 'nothing to confirm'})
            report['status'] = 'confirmed'
        else:
            reports[body['id']] = dict(body, status='approved')
        self.reply(200, {'ok': True})

    do_GET = do_POST = do_PUT = handle_any

    def log_message(self, template, *args):
        print(self.command, urlsplit(self.path).path, args[1] if len(args) > 1 else '')

if __name__ == '__main__':
    reset()
    ThreadingHTTPServer(('', 8080), Handler).serve_forever()
