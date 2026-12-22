# Roadmap and choices

## Next

1. **Bika side of phase 1**, in liberia.lis: indicator calculation, report with approval and confirmation, and the
   endpoints of [the contract](../contracts/bika-interop.yaml). `dev/bika-mock` is replaced by a real site for the tests.
2. **HMIS codes**, see the [mapping guide](mapping.md), then a pilot on one or two laboratories in `manual` mode.
3. **Phase 2**: F3 products, F4 stock, F5 consumption. Blocked until DPS says which system runs where, and which one
   holds the laboratory stock.

## How the next phases fit in

- Flows F5 and F6 use the same `exchange` table (column `flow`) and the same retry, parking and replay rules.
- One adapter service per eLMIS, `elis.adapter.<system>`, all with the same operations: `get_products`, `get_stock`,
  `post_consumption`, `create_requisition`, `get_requisition_status`. `elmis` in `sites.ini` picks the adapter.
- New mapping files: `lab_products.ini` and `consumption_per_test.ini`. `facilities.ini` already has the sections.

## Choices that differ from the specification v0.1

| Specification | Here | Why |
|---|---|---|
| Zato 3.2, version to confirm | Zato 4.1 | current version, official image |
| HAPI FHIR holds facilities, terminology and reports from the start | config tables in git, HAPI FHIR later | nothing else reads this data in phase 1. FHIR comes when another system needs it |
| `elis.meta.sync-orgunits` and `sync-datasets` | one service, `elis.meta.sync` | they always run together |
| `elis.aggregate.to-dhis2` | `elis.aggregate.deliver`, plus `retry` | one attempt at one report, and what is due |

The feasibility note places mSupply consumption and OpenLMIS requisitions in phase 1. This repository follows the
specification, where phase 1 is DHIS2 only.
