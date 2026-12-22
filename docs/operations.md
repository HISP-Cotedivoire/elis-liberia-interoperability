# Operations

## Install on a server

1. Copy `.env.example` to `.env` and fill it in: one different secret per variable, the real addresses, and
   `ZATO_IMAGE` pinned by digest. `.env` is readable by its owner only.
2. In DHIS2: a dedicated user with data entry rights on the pilot org units and the eLIS dataset, nothing more, and a
   personal access token for `DHIS2_TOKEN`. Note its expiry date.
3. `docker compose up -d` (without `compose.dev.yml`).
4. Ports 8183 (dashboard) and 11223 (API) listen on the server itself only. Reach the dashboard through the VPN or an
   SSH tunnel. Only expose the API behind a TLS reverse proxy, if the monitoring needs it.
5. Back up the `elis` database daily. It is the only state to keep: Zato rebuilds itself from this repository at each
   start, and its own audit log does not survive a restart.

A start takes a few minutes and installs Python packages from the Internet. To update Zato, change the digest in
`ZATO_IMAGE`: automatic updates at start-up are off.

A changed `.env` needs `docker compose up -d zato`. Changed mappings, schedule or code need `docker compose restart zato`.

## Operations API

Basic authentication, user `elis-admin`, password `ADMIN_API_PASSWORD`. `curl` asks for it.

```bash
curl -u elis-admin http://localhost:11223/elis/v1/admin/status
curl -u elis-admin 'http://localhost:11223/elis/v1/admin/exchanges?status=parked'
curl -u elis-admin -d '{"flow": "F1"}' http://localhost:11223/elis/v1/admin/run
curl -u elis-admin -d '{"error_class": "auth"}' http://localhost:11223/elis/v1/admin/replay
```

`status` answers HTTP 503 when a person has to act: a message parked for over 24 hours, or F1 failing or not running
for 3 days. Point the monitoring there. `/zato/ping` only says that Zato is up.

## When a message stops

| Status | Error class | Cause | What to do |
|---|---|---|---|
| `retry` | transient | network, or DHIS2 down | nothing, it is retried |
| `parked` | transient | six attempts failed | check DHIS2, then replay the class |
| `parked` | auth | token expired or rights missing | new token in `.env`, restart Zato, replay the class |
| `parked` | mapping | unknown code, wrong period, bad value | fix the mapping, or approve a new version in Bika. Run F1, then replay by id |
| `failed` | business | DHIS2 refuses the data | read `message` with HMIS, fix, replay by id |
| `superseded` | – | a newer version arrived | nothing |

A replay keeps the transaction id. The manager confirms again after a `failed` one.

## Schedule (UTC, Liberia's time)

F1 every day at 01:00. F2 every 5 minutes. Retries and unacknowledged statuses every minute.

## Data

The exchange store holds counts per laboratory, no patient data. Nothing is deleted automatically: how long to keep it
(13 months proposed in the specification) is still to be confirmed.
