# eLIS Liberia – interoperability layer

Connects the national laboratory system (Bika LIMS with the
[liberia.lis](https://github.com/HISP-Cotedivoire/liberia.lis) add-on) to DHIS2, and later to the eLMIS
(Open mSupply, OpenLMIS), through [Zato](https://zato.io) 4.1.

![Architecture](docs/architecture.png)

| Phase | Flows | State |
|---|---|---|
| 0–1 | F1 facilities and dataset structure, F2 monthly aggregate report to DHIS2 | **in this repository**, tested against a simulated Bika |
| 2 | F3 products, F4 stock, F5 consumption | [planned](docs/roadmap.md) |
| 3 | F6 requisitions, automatic mode for more sites | planned |
| 4 | Tracker, EMR, national layer | optional |

The Bika side (indicator calculation, approval screen, endpoints) is **not** written yet. It is the next step, in
liberia.lis, and [contracts/bika-interop.yaml](contracts/bika-interop.yaml) says what it must expose.

## Try it

Docker with about 5 GB of memory free, and Python 3.

```bash
scripts/dev-up.sh        # Zato, PostgreSQL, a local DHIS2 2.40 with test metadata, a simulated Bika
python3 scripts/e2e.py   # the whole path, errors included
scripts/run-tests.sh     # unit and service tests, without the stack
```

`dev-up.sh` generates the secrets into `.env`, which is never committed.

## How a report travels

1. The lab manager approves the monthly report in Bika. Zato collects it (every 5 minutes).
2. Zato translates the codes. **One unknown code stops the whole report**: nothing is left out silently.
3. Zato reads what DHIS2 holds, then asks DHIS2 for a dry run. Bika shows the result.
4. The lab manager confirms (`manual` sites). An `automatic` site skips this step when there is nothing to review.
5. Zato imports the values and sends the outcome back to Bika.

If DHIS2 changed between steps 3 and 5, the manager is asked again. Network errors are retried after 1, 5, 15, 60
and 240 minutes, then the message is parked for a person. Sending the same report twice is harmless.

## What is where

```
docker-compose.yml        Zato and PostgreSQL (servers and developers)
compose.dev.yml           adds the local DHIS2 and the simulated Bika
contracts/                API contract for Bika, example messages
db/init/                  exchange store: every message, what was sent, what came back
zato/config/enmasse/      connections, security, schedule
zato/config/user-conf/    code mappings: sites, facilities, datasets, indicators
zato/impl/src/elis/       rules.py (pure logic), store.py (SQL), meta.py (F1), aggregate.py (F2), admin.py
zato/testing/tests/       tests
docs/                     mapping guide, operations, roadmap
```

More: [mapping guide](docs/mapping.md) · [operations](docs/operations.md) · [roadmap and choices](docs/roadmap.md)
