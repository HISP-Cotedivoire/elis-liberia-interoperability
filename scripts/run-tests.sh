#!/bin/sh
# Unit and service tests. Needs Docker (throwaway PostgreSQL) and Python 3.10+.
set -e
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
# Install only when the requirements changed
cmp -s requirements-test.txt .venv/installed.txt || {
  .venv/bin/pip install -q --disable-pip-version-check -r requirements-test.txt
  cp requirements-test.txt .venv/installed.txt
}
db=$(docker run -d --rm -e POSTGRES_PASSWORD=test -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data postgres:16-alpine)
trap 'docker stop -t 0 "$db" >/dev/null' EXIT
# The image starts a temporary server first, reachable by socket only: wait on TCP
until docker exec "$db" pg_isready -q -h 127.0.0.1 -U postgres; do sleep 0.3; done
ELIS_TEST_DB_PORT=$(docker port "$db" 5432 | sed 's/.*://') PYTHONPATH=zato/impl/src \
  .venv/bin/python -m pytest -q -p no:cacheprovider zato/testing/tests "$@"
