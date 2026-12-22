-- Exchange store: every message collected, what was sent, what came back.

CREATE TABLE exchange (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- transaction id, sent as X-Correlation-ID
    flow            text        NOT NULL,                         -- F2, later F5, F6
    site            text        NOT NULL,                         -- Bika site id
    dataset         text        NOT NULL,
    period          text        NOT NULL,
    report_id       text        NOT NULL,                         -- id of the report in Bika
    version         integer     NOT NULL,
    status          text        NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'ready', 'retry', 'sent', 'sent_with_warnings', 'failed', 'parked', 'superseded')),
    confirmed       boolean     NOT NULL DEFAULT false,           -- the lab manager accepted the dry run
    attempts        integer     NOT NULL DEFAULT 0,
    next_attempt_at timestamptz,
    locked_until    timestamptz,
    replays         integer     NOT NULL DEFAULT 0,
    error_class     text,                                         -- transient, mapping, business, auth
    message         text,
    payload         jsonb       NOT NULL,                         -- as received from Bika
    mapped          jsonb,                                        -- dataValueSet sent to DHIS2
    review          jsonb,                                        -- dry run result shown to the lab manager
    response        jsonb,                                        -- DHIS2 import summary
    bika_status     text,                                         -- last status Bika acknowledged
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    sent_at         timestamptz,
    UNIQUE (flow, site, dataset, period, version)
);
CREATE INDEX exchange_status_idx ON exchange (status, next_attempt_at);

-- Copy of the DHIS2 metadata eLIS depends on, refreshed by flow F1.
CREATE TABLE org_unit (
    code        text PRIMARY KEY,
    uid         text NOT NULL,
    name        text NOT NULL,
    parent_uid  text,
    level       integer,
    path        text,
    closed_date text,
    seen_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dataset (
    code        text PRIMARY KEY,                                 -- DHIS2 dataset code
    uid         text NOT NULL,
    name        text NOT NULL,
    period_type text NOT NULL,
    org_units   jsonb NOT NULL,                                   -- uids the dataset is assigned to
    elements    jsonb NOT NULL,                                   -- {"DE_CODE": {"uid","name","combos": {"COC_CODE": "uid"}}}
    seen_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sync_run (
    id          bigserial PRIMARY KEY,
    flow        text NOT NULL,
    is_ok       boolean NOT NULL,
    problems    jsonb NOT NULL DEFAULT '[]',
    finished_at timestamptz NOT NULL DEFAULT now()
);
