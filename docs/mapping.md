# Mapping guide

The mappings are the `.ini` files of [zato/config/user-conf](../zato/config/user-conf). Git is the reference: change
a file through a pull request, not in the dashboard (the project is mounted read-only). `scripts/run-tests.sh` checks that
the files agree with each other.

Apply a change with `docker compose restart zato`, about two minutes. Zato announces a reload without restart, but it did
not happen in our tests on Docker Desktop for Mac. It has not been tried on a Linux server.

**All DHIS2 codes in this repository are those of the local test instance.** HMIS has to give the real ones.

## Connect a laboratory

1. `sites.ini`: a section named after the Bika site id. Start with `mode = manual`.
2. `facilities.ini`: the site under `[BIKA]` and its org unit code under `[DHIS2]`, both with the same national
   facility code. That code is the pivot, and appears once per section.
3. In DHIS2: the org unit has a code, the dataset is assigned to it, and the integration user can capture data for it.
4. Create the Bika technical account in the new site.
5. Run F1 (see [operations](operations.md)). It lists whatever is missing.

## Connect an indicator

1. In DHIS2: the data element has a code, belongs to the dataset, and its category option combos have codes.
2. `indicators.ini`, in the section of the report: `INDICATOR/STRATUM = DATA_ELEMENT/CATEGORY_OPTION_COMBO`, or
   `INDICATOR = DATA_ELEMENT` without disaggregation. Two indicators cannot feed the same cell.
3. Run F1. It checks every line against DHIS2 and sends the list of expected indicators to Bika.

## To agree with HMIS before the pilot

| Question | Where it goes |
|---|---|
| Codes of the dataset, data elements and category option combos | `datasets.ini`, `indicators.ini` |
| Org unit codes of the pilot laboratories, and the national facility code | `facilities.ini` |
| May eLIS replace a value typed by hand, once the manager confirms? | `overwrite` in `datasets.ini` |
| May eLIS mark the dataset complete? | `complete` in `datasets.ini` |
| May eLIS delete a value that is no longer reported? | not done today, listed as a warning |
