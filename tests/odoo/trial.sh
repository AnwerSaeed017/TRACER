#!/usr/bin/env bash
# A real Odoo beside a new TRACER, one disruption through both. Look at them afterwards:
# TRACER http://127.0.0.1:8002, Odoo http://127.0.0.1:8069. Remove them with: bash tests/odoo/trial.sh down
set -euo pipefail
cd "$(dirname "$0")/../.."
export COMPOSE_PROJECT_NAME=tracer-odoo COMPOSE_FILE=compose.yaml:tests/odoo/compose.yaml COMPOSE_PATH_SEPARATOR=:
export PUBLISHED_PORT=8002 POSTGRES_PASSWORD CONNECTOR_TOKEN CONNECTORS=[]
POSTGRES_PASSWORD=$(openssl rand -hex 24) CONNECTOR_TOKEN=$(openssl rand -hex 24)
docker compose down --volumes
[ "${1:-}" = down ] && exit

docker compose up --detach --wait --wait-timeout 400 api odoo-connector
tenant=$(docker compose exec -T api tracer tenant create --name Acme --namespace acme | grep -oE '[0-9a-f]{8}-[0-9a-f-]{27}' | head -1)
target() { echo "{\"tenant_id\": \"$tenant\", \"target\": \"$1\", \"base_url\": \"http://odoo-connector:8200\", \"token\": \"$CONNECTOR_TOKEN\"}"; }
CONNECTORS="[$(target erp), $(target wms)]"
docker compose up --detach --wait api worker
TRACER_TOKEN=$(docker compose exec -T api tracer token issue --tenant "$tenant" --name Trial --role admin)
export TRACER_TOKEN TRACER_URL=http://127.0.0.1:8002 CONNECTOR_URL=http://127.0.0.1:8200 ODOO_URL=http://127.0.0.1:8069
uv run --locked python -m tests.odoo.trial
