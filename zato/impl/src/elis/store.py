# -*- coding: utf-8 -*-
""" The exchange store: SQL used by the services. `conn` is Zato's self.out.sql['elis'].
"""

# stdlib
import json

def _json(value):
    return None if value is None else json.dumps(value)

def _first(rows):
    return dict(rows[0]) if rows else None

# ################################################################################################################################

def add_report(conn, flow, site, report):
    """ Records a report once and returns its row. A newer version replaces the older ones not sent yet.
    """
    params = {
        'flow': flow, 'site': site, 'dataset': report['dataset'], 'period': str(report['period']),
        'report_id': str(report['id']), 'version': report['version'], 'payload': _json(report),
    }
    conn.execute("""
        INSERT INTO exchange (flow, site, dataset, period, report_id, version, payload)
        VALUES (:flow, :site, :dataset, :period, :report_id, :version, CAST(:payload AS jsonb))
        ON CONFLICT (flow, site, dataset, period, version) DO NOTHING
    """, params)
    conn.execute("""
        UPDATE exchange e SET status = 'superseded', updated_at = now()
        WHERE flow = :flow AND site = :site AND dataset = :dataset AND period = :period
          AND EXISTS (
              SELECT 1 FROM exchange n WHERE n.flow = e.flow AND n.site = e.site AND n.dataset = e.dataset
                 AND n.period = e.period AND n.version > e.version)
          AND status IN ('pending', 'ready', 'retry', 'failed', 'parked')
    """, params)
    return _first(conn.execute("""
        SELECT id::text AS id, status, payload FROM exchange
        WHERE flow = :flow AND site = :site AND dataset = :dataset AND period = :period AND version = :version
    """, params))

def confirm(conn, exchange_id):
    conn.execute("""
        UPDATE exchange SET confirmed = true, status = 'pending', bika_status = NULL, updated_at = now()
        WHERE id = CAST(:id AS uuid) AND status = 'ready'
    """, {'id': exchange_id})

def claim(conn, exchange_id):
    """ Takes a message for processing, None when it is not due or another run has it.
    A newer version always wins, and two versions of the same report are never in flight together.
    """
    return _first(conn.execute("""
        UPDATE exchange e SET locked_until = now() + interval '10 minutes', attempts = attempts + 1, updated_at = now()
        WHERE id = CAST(:id AS uuid) AND status IN ('pending', 'retry')
          AND (locked_until IS NULL OR locked_until < now())
          AND NOT EXISTS (
              SELECT 1 FROM exchange n WHERE n.flow = e.flow AND n.site = e.site AND n.dataset = e.dataset
                 AND n.period = e.period AND n.id <> e.id AND (n.version > e.version OR n.locked_until > now()))
        RETURNING id::text AS id, flow, site, dataset, period, report_id, version, confirmed, attempts, payload, review
    """, {'id': exchange_id}))

def finish(conn, exchange_id, status, error_class=None, message=None, retry_minutes=None,
           mapped=None, review=None, response=None):
    """ Records the outcome of an attempt. Attempts are counted per step: an outcome other than a retry resets them.
    """
    conn.execute("""
        UPDATE exchange SET
            status = CASE WHEN status = 'superseded' AND :status NOT IN ('sent', 'sent_with_warnings')
                     THEN status ELSE :status END,
            error_class = :error_class, message = :message, locked_until = NULL, updated_at = now(),
            attempts = CASE WHEN :status = 'retry' THEN attempts ELSE 0 END,
            confirmed = CASE WHEN :status = 'ready' THEN false ELSE confirmed END,
            next_attempt_at = now() + make_interval(mins => CAST(:retry_minutes AS integer)),
            mapped = COALESCE(CAST(:mapped AS jsonb), mapped),
            review = COALESCE(CAST(:review AS jsonb), review),
            response = COALESCE(CAST(:response AS jsonb), response),
            sent_at = CASE WHEN :status IN ('sent', 'sent_with_warnings') THEN now() ELSE sent_at END
        WHERE id = CAST(:id AS uuid)
    """, {
        'id': exchange_id, 'status': status, 'error_class': error_class, 'message': message,
        'retry_minutes': retry_minutes, 'mapped': _json(mapped), 'review': _json(review), 'response': _json(response),
    })

def last_sent(conn, row):
    """ Values eLIS sent last for the same site, dataset and period.
    """
    found = _first(conn.execute("""
        SELECT mapped FROM exchange
        WHERE flow = :flow AND site = :site AND dataset = :dataset AND period = :period
          AND status IN ('sent', 'sent_with_warnings')
        ORDER BY sent_at DESC LIMIT 1
    """, {key: row[key] for key in ('flow', 'site', 'dataset', 'period')}))
    return found['mapped']['dataValues'] if found else []

# ################################################################################################################################

def due(conn):
    """ Messages to process now: new ones, retries whose time has come, and those a stopped server left locked.
    """
    return [row['id'] for row in conn.execute("""
        SELECT id::text AS id FROM exchange
        WHERE (status = 'pending' OR (status = 'retry' AND next_attempt_at <= now()))
          AND (locked_until IS NULL OR locked_until < now())
        ORDER BY site, created_at LIMIT 200
    """, {})]

def to_notify(conn):
    """ Messages whose status Bika has not acknowledged.
    """
    return [dict(row) for row in conn.execute("""
        SELECT id::text AS id, site, report_id, version, status, error_class, message, review, response FROM exchange
        WHERE status IN ('ready', 'retry', 'sent', 'sent_with_warnings', 'failed', 'parked')
          AND bika_status IS DISTINCT FROM status
        ORDER BY updated_at LIMIT 200
    """, {})]

def set_notified(conn, exchange_id, status):
    conn.execute('UPDATE exchange SET bika_status = :status WHERE id = CAST(:id AS uuid)',
        {'id': exchange_id, 'status': status})

def replay(conn, exchange_id=None, error_class=None):
    """ Puts failed or parked messages back in the queue: one by id, or all those of an error class.
    """
    rows = conn.execute("""
        UPDATE exchange SET status = 'pending', attempts = 0, replays = replays + 1, error_class = NULL, message = NULL,
            next_attempt_at = NULL, locked_until = NULL, bika_status = NULL,
            confirmed = confirmed AND status <> 'failed', updated_at = now()
        WHERE status IN ('parked', 'failed')
          AND (id = CAST(:id AS uuid) OR (CAST(:id AS uuid) IS NULL AND error_class = :error_class))
        RETURNING id::text AS id
    """, {'id': exchange_id, 'error_class': error_class})
    return [row['id'] for row in rows]

def exchanges(conn, status=None, site=None):
    return [dict(row) for row in conn.execute("""
        SELECT id::text AS id, flow, site, dataset, period, version, status, attempts, replays, error_class, message,
               bika_status, updated_at::text AS updated_at, next_attempt_at::text AS next_attempt_at
        FROM exchange
        WHERE (CAST(:status AS text) IS NULL OR status = :status) AND (CAST(:site AS text) IS NULL OR site = :site)
        ORDER BY updated_at DESC LIMIT 200
    """, {'status': status, 'site': site})]

def overview(conn):
    counts = {row['status']: row['total'] for row in conn.execute(
        'SELECT status, count(*) AS total FROM exchange GROUP BY status', {})}
    parked = _first(conn.execute(
        "SELECT min(updated_at)::text AS oldest, min(updated_at) < now() - interval '24 hours' AS is_late "
        "FROM exchange WHERE status = 'parked'", {}))
    sync = _first(conn.execute(
        "SELECT is_ok, problems, finished_at::text AS finished_at, finished_at < now() - interval '3 days' AS is_late "
        "FROM sync_run WHERE flow = 'F1' ORDER BY id DESC LIMIT 1", {}))
    return counts, parked, sync

# ################################################################################################################################

def org_unit(conn, code):
    return _first(conn.execute('SELECT code, uid, name FROM org_unit WHERE code = :code AND closed_date IS NULL', {'code': code}))

def dataset(conn, code):
    return _first(conn.execute(
        'SELECT code, uid, name, period_type, org_units, elements FROM dataset WHERE code = :code', {'code': code}))

def save_org_units(conn, units):
    """ Replaces the copy of the org units in one statement, so a reader never sees it half filled.
    """
    conn.execute("""
        WITH incoming AS (
            SELECT * FROM jsonb_to_recordset(CAST(:units AS jsonb)) AS x(
                code text, uid text, name text, parent_uid text, level integer, path text, closed_date text)
        ), gone AS (
            DELETE FROM org_unit WHERE code NOT IN (SELECT code FROM incoming)
        )
        INSERT INTO org_unit (code, uid, name, parent_uid, level, path, closed_date)
        SELECT code, uid, name, parent_uid, level, path, closed_date FROM incoming
        ON CONFLICT (code) DO UPDATE SET uid = excluded.uid, name = excluded.name, parent_uid = excluded.parent_uid,
            level = excluded.level, path = excluded.path, closed_date = excluded.closed_date, seen_at = now()
    """, {'units': _json(units)})

def save_dataset(conn, item):
    params = dict(item, org_units=_json(item['org_units']), elements=_json(item['elements']))
    conn.execute("""
        INSERT INTO dataset (code, uid, name, period_type, org_units, elements)
        VALUES (:code, :uid, :name, :period_type, CAST(:org_units AS jsonb), CAST(:elements AS jsonb))
        ON CONFLICT (code) DO UPDATE SET uid = excluded.uid, name = excluded.name, period_type = excluded.period_type,
            org_units = excluded.org_units, elements = excluded.elements, seen_at = now()
    """, params)

def save_sync(conn, flow, is_ok, problems):
    conn.execute('INSERT INTO sync_run (flow, is_ok, problems) VALUES (:flow, :is_ok, CAST(:problems AS jsonb))',
        {'flow': flow, 'is_ok': is_ok, 'problems': _json(problems)})
