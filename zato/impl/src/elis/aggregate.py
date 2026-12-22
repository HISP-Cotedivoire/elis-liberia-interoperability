# -*- coding: utf-8 -*-
""" Flow F2: aggregate laboratory reports, Bika to DHIS2.

approved in Bika -> collected -> dry run -> [confirmed by the lab manager] -> imported -> status back in Bika
"""

# Zato
from zato.server.service import Service

# eLIS
from elis import rules, store

CODE_SCHEMES = {
    'dataSetIdScheme': 'CODE',
    'orgUnitIdScheme': 'CODE',
    'dataElementIdScheme': 'CODE',
    'categoryOptionComboIdScheme': 'CODE',
}

# ################################################################################################################################

class CollectReports(Service):
    """ Polls every active site for approved and confirmed reports. A site that does not answer does not stop the others.
    """
    name = 'elis.aggregate.collect'

    def handle(self):
        conn = self.out.sql['elis']
        collected, problems = 0, []
        for site, settings in self.config.sites.items():
            if not settings['active']:
                continue
            for status in 'approved', 'confirmed':
                try:
                    collected += self.collect(conn, site, status, problems)
                except Exception as e:
                    problems.append(f'{site}: {e}')
                    break
        for problem in problems:
            self.logger.warning('F2: %s', problem)
        self.invoke('elis.aggregate.retry')
        self.response.payload = {'collected': collected, 'problems': problems}

    def collect(self, conn, site, status, problems):
        response = self.rest['bika.reports'].get(params={'site': site, 'status': status})
        if response.status_code != 200:
            raise Exception(f'Bika answered HTTP {response.status_code}')

        reports = response.data['reports']
        for report in reports:

            # Without these there is no row to record the problem on
            missing = [key for key in ('id', 'version', 'dataset', 'period') if not report.get(key)]
            if missing:
                problems.append(f'{site}: report without {", ".join(missing)}')
                continue

            row = store.add_report(conn, 'F2', site, report)
            if row['payload']['values'] != report.get('values'):
                problems.append(f'{site}: report {report["id"]} v{report["version"]} changed after approval, change ignored')
            elif status == 'confirmed' and row['status'] == 'ready':
                store.confirm(conn, row['id'])
        return len(reports)

# ################################################################################################################################

class RetryDue(Service):
    """ Delivers what is due and repeats the statuses Bika has not acknowledged.
    """
    name = 'elis.aggregate.retry'

    def handle(self):
        conn = self.out.sql['elis']
        for exchange_id in store.due(conn):
            outcome = self.invoke('elis.aggregate.deliver', {'id': exchange_id})
            # DHIS2 does not answer: the others wait for the next run instead of timing out one after the other
            if outcome and outcome['error_class'] == 'transient':
                break
        for row in store.to_notify(conn):
            self.notify(conn, row)

    def notify(self, conn, row):
        body = {
            'version': row['version'],
            'status': 'ready_to_commit' if row['status'] == 'ready' else row['status'],
            'transaction_id': row['id'],
            'message': row['message'],
            'review': row['review'],
            'result': row['response'],
        }
        params = {'site': row['site'], 'report_id': row['report_id']}
        try:
            response = self.rest['bika.report.status'].post(body, params, headers={'X-Correlation-ID': row['id']})
        except Exception as e:
            self.logger.warning('F2: %s: status not delivered to Bika: %s', row['id'], e)
            return
        if response.status_code < 400:
            store.set_notified(conn, row['id'], row['status'])
        else:
            self.logger.warning('F2: %s: status not delivered to Bika: HTTP %s', row['id'], response.status_code)

# ################################################################################################################################

class RemoteError(Exception):
    """ DHIS2 answered with an error.
    """
    def __init__(self, error_class, message):
        super().__init__(message)
        self.error_class = error_class

class DeliverReport(Service):
    """ One attempt at one report. Safe to repeat: DHIS2 values are keyed by data element, period, org unit and combo.
    """
    name = 'elis.aggregate.deliver'
    input = 'id'

    def handle(self):
        conn = self.out.sql['elis']
        row = store.claim(conn, self.request.input.id)
        if not row:
            return
        self.headers = {'X-Correlation-ID': row['id']}
        try:
            outcome = self.deliver(conn, row)
        except rules.MappingError as e:
            outcome = {'status': 'parked', 'error_class': 'mapping', 'message': str(e)}
        except RemoteError as e:
            if e.error_class == 'transient':
                outcome = self.later(row, str(e))
            else:
                status = 'failed' if e.error_class == 'business' else 'parked'
                outcome = {'status': status, 'error_class': e.error_class, 'message': str(e)}
        except Exception as e:
            # Timeouts and refused connections, and anything unforeseen: never lost, parked after the last attempt
            self.logger.exception('F2: %s', row['id'])
            outcome = self.later(row, f'{type(e).__name__}: {getattr(e, "msg", None) or e}')

        store.finish(conn, row['id'], **outcome)
        self.response.payload = {'status': outcome['status'], 'error_class': outcome.get('error_class')}
        self.logger.info('F2: %s %s %s %s v%s -> %s %s', row['id'], row['site'], row['dataset'], row['period'],
            row['version'], outcome['status'], outcome.get('message') or '')

    def later(self, row, message):
        wait = rules.retry_wait(row['attempts'])
        if wait is None:
            return {'status': 'parked', 'error_class': 'transient', 'message': message}
        minutes = int(wait.total_seconds() // 60)
        return {'status': 'retry', 'error_class': 'transient', 'message': message, 'retry_minutes': minutes}

    # ############################################################################################################################

    def deliver(self, conn, row):
        site, name = row['site'], row['dataset']
        settings = self.config.datasets.get(name)
        if not settings:
            raise rules.MappingError([f'report `{name}` is not in datasets.ini'])

        # Translate, against the metadata of the last F1 run
        unit_code = self.config.facilities.translate(source='BIKA', code=site, target='DHIS2')
        unit = store.org_unit(conn, unit_code) if unit_code else None
        meta = store.dataset(conn, str(settings['dhis2_code']))
        mapped = rules.map_report(row['payload'], settings, self.config.indicators[name], unit, meta)

        # Compare with what DHIS2 holds, then ask it what it would do
        current = self.current_values(meta, unit, mapped['period'])
        review = rules.compare(mapped['dataValues'], current, store.last_sent(conn, row))
        if not settings['overwrite']:
            mapped = rules.without_differences(mapped, review)
            if not mapped['dataValues']:
                return {'status': 'sent_with_warnings', 'review': review, 'mapped': mapped,
                    'message': 'nothing to send, DHIS2 already holds every value'}

        dry_run = self.send(mapped, dry_run=True)
        review.update(conflicts=dry_run['conflicts'], ignored=dry_run['ignored'], overwrite=bool(settings['overwrite']))
        if rules.is_rejected(dry_run):
            return {'status': 'failed', 'error_class': 'business', 'mapped': mapped, 'review': review, 'response': dry_run,
                'message': '; '.join(dry_run['conflicts']) or dry_run['description'] or 'rejected by DHIS2'}

        mode = self.config.sites[site]['mode']
        if rules.needs_confirmation(mode, row['confirmed'], review, row['review']):
            return {'status': 'ready', 'mapped': mapped, 'review': review}

        # The real import
        result = self.send(mapped, dry_run=False)
        outcome = {'mapped': mapped, 'review': review, 'response': result}
        if rules.is_rejected(result):
            return dict(outcome, status='failed', error_class='business',
                message='; '.join(result['conflicts']) or result['description'] or 'rejected by DHIS2')

        warnings = list(result['conflicts'])
        if not settings['overwrite']:
            warnings += [f'{item["cell"]}: DHIS2 keeps {item["dhis2"]}, eLIS has {item["elis"]}'
                for item in review['differences']]
        warnings += [f'{cell}: no longer in the report, DHIS2 keeps its value' for cell in review['no_longer_reported']]

        if settings['complete'] and not warnings:
            problem = self.complete(meta, unit, mapped['period'])
            if problem:
                warnings.append(problem)

        return dict(outcome, status='sent_with_warnings' if warnings else 'sent', message='; '.join(warnings) or None)

    # ############################################################################################################################

    def current_values(self, meta, unit, period):
        params = dict(CODE_SCHEMES, dataSet=meta['uid'], orgUnit=unit['uid'], period=period)
        response = self.rest['dhis2.data-values'].get(params=params, headers=self.headers)
        self.check(response, 'reading current values')
        return response.data.get('dataValues') or []

    def send(self, mapped, dry_run):
        params = dict(CODE_SCHEMES, importStrategy='CREATE_AND_UPDATE', dryRun='true' if dry_run else 'false')
        response = self.rest['dhis2.data-values'].post(mapped, params, headers=self.headers)

        # HTTP 409 carries an import summary like a success does
        if response.status_code != 409:
            self.check(response, 'dry run' if dry_run else 'import')
        return rules.import_summary(response.data)

    def complete(self, meta, unit, period):
        """ Marks the dataset complete. The values are in already, so a refusal is a warning, not a failure.
        """
        body = {'completeDataSetRegistrations': [
            {'dataSet': meta['uid'], 'period': period, 'organisationUnit': unit['uid'], 'completed': True}]}
        response = self.rest['dhis2.completeness'].post(body, {}, headers=self.headers)
        if response.status_code >= 400:
            return f'dataset not marked complete, HTTP {response.status_code}'

    def check(self, response, what):
        error_class = rules.classify_http(response.status_code)
        if error_class:
            data = response.data if isinstance(response.data, dict) else {}
            detail = data.get('message') or ''
            raise RemoteError(error_class, f'DHIS2 {what}: HTTP {response.status_code} {detail}'.strip())
