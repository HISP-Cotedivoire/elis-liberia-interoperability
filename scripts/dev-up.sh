#!/bin/sh
# Starts the whole developer stack: DHIS2 with test metadata, a simulated Bika, PostgreSQL and Zato.
# Secrets are generated into .env on the first run. Safe to run again.
set -e
cd "$(dirname "$0")/.."
umask 077

if [ ! -f .env ]; then
  python3 - <<'PY'
import re, secrets
text = open('.env.example').read()
text = re.sub(r'^(\w+(?:PASSWORD))=$', lambda m: f'{m[1]}={secrets.token_hex(20)}', text, flags=re.M)
open('.env', 'w').write(re.sub(r'^DHIS2_TOKEN=$', 'DHIS2_TOKEN=to-be-created', text, flags=re.M))
PY
  echo "Created .env with generated secrets"
fi

compose() { docker compose -f docker-compose.yml -f compose.dev.yml "$@"; }

compose up -d --quiet-pull db dhis2 bika-mock
if grep -q '^DHIS2_TOKEN=to-be-created$' .env; then
  token=$(python3 dev/dhis2/seed.py)
  TOKEN="$token" python3 - <<'PY'
import os
text = open('.env').read()
open('.env', 'w').write(text.replace('DHIS2_TOKEN=to-be-created', 'DHIS2_TOKEN=' + os.environ['TOKEN']))
PY
fi
compose up -d --quiet-pull zato

echo "Waiting for Zato..."
i=0
# Zato answers before our configuration is imported: 401 means that our API is there and asks for a login
until [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:11223/elis/v1/admin/status)" = 401 ]; do
  i=$((i + 1)); [ $i -lt 300 ] || { echo "Zato did not start: docker compose logs zato" >&2; exit 1; }
  sleep 2
done
cat <<'MSG'
Ready.
  Zato dashboard   http://localhost:8183   (admin, ZATO_DASHBOARD_PASSWORD in .env)
  Operations API   http://localhost:11223/elis/v1/admin/status   (elis-admin, ADMIN_API_PASSWORD in .env)
  DHIS2            http://localhost:8085
  Simulated Bika   http://localhost:8095/_mock/state
Next: python3 scripts/e2e.py
MSG
