# -*- coding: utf-8 -*-
""" Operations API, for the support team and the monitoring.
"""

# stdlib
from uuid import UUID

# Zato
from zato.server.service import Service

# eLIS
from elis import store

ERROR_CLASSES = 'transient', 'mapping', 'business', 'auth'
JOBS = {'F1': 'elis.meta.sync', 'F2': 'elis.aggregate.collect'}

class Status(Service):
    """ Is anything waiting for a person? HTTP 503 when it is, so a plain HTTP monitor can raise the alert.
    """
    name = 'elis.admin.status'

    def handle(self):
        counts, parked, sync = store.overview(self.out.sql['elis'])
        alerts = []
        if parked and parked['is_late']:
            alerts.append(f'a message is parked since {parked["oldest"]}')
        if not sync:
            alerts.append('F1 has never run')
        elif sync['is_late']:
            alerts.append(f'F1 has not run since {sync["finished_at"]}')
        elif not sync['is_ok']:
            alerts.append('F1 failed on its last run')
        self.response.payload = {'is_ok': not alerts, 'alerts': alerts, 'exchanges': counts, 'last_F1': sync}
        if alerts:
            self.response.status_code = 503

class Exchanges(Service):
    """ Latest messages, by status and site.
    """
    name = 'elis.admin.exchanges'
    input = '-status', '-site'

    def handle(self):
        request = self.request.input
        rows = store.exchanges(self.out.sql['elis'], request.status or None, request.site or None)
        self.response.payload = {'exchanges': rows}

class Replay(Service):
    """ Puts messages back in the queue once their cause is fixed: {"id": "..."} or {"error_class": "auth"}.
    """
    name = 'elis.admin.replay'
    input = '-id', '-error_class'

    def handle(self):
        exchange_id, error_class = self.request.input.id or None, self.request.input.error_class or None
        try:
            exchange_id = str(UUID(exchange_id)) if exchange_id else None
        except ValueError:
            return self.refuse('id is not a transaction id')
        if bool(exchange_id) == bool(error_class):
            return self.refuse('give id or error_class')
        if error_class and error_class not in ERROR_CLASSES:
            return self.refuse(f'error_class is one of {", ".join(ERROR_CLASSES)}')
        self.response.payload = {'replayed': store.replay(self.out.sql['elis'], exchange_id, error_class)}

    def refuse(self, message):
        self.response.status_code = 400
        self.response.payload = {'error': message}

class Run(Service):
    """ Runs a flow now instead of waiting for its schedule: {"flow": "F1"}.
    """
    name = 'elis.admin.run'
    input = 'flow'

    def handle(self):
        service = JOBS.get(self.request.input.flow)
        if not service:
            self.response.status_code = 400
            self.response.payload = {'error': f'flow is one of {", ".join(JOBS)}'}
            return
        self.response.payload = self.invoke(service)
