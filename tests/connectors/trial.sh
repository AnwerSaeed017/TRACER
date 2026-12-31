#!/usr/bin/env bash
# A real business system beside a new TRACER, and disruptions through both:
#     bash tests/connectors/trial.sh odoo | erpnext        look at them afterwards (addresses below)
#     bash tests/connectors/trial.sh odoo down             remove them
set -euo pipefail
cd "$(dirname "$0")/../.."
system=${1:?odoo or erpnext}
case $system in
  odoo) erp=http://127.0.0.1:8069 before=odoo ;;
  erpnext) erp=http://127.0.0.1:8071 before=erpnext ;;
esac
export COMPOSE_PROJECT_NAME=tracer-$system COMPOSE_FILE=compose.yaml:tests/connectors/$system.yaml COMPOSE_PATH_SEPARATOR=:
export PUBLISHED_PORT=8002 POSTGRES_PASSWORD CONNECTOR_TOKEN CONNECTORS=[]
POSTGRES_PASSWORD=$(openssl rand -hex 24) CONNECTOR_TOKEN=$(openssl rand -hex 24)
docker compose down --volumes
[ "${2:-}" = down ] && exit

docker compose up --build --detach --wait --wait-timeout 600 api "$before"
prepare=tests/connectors/$system.sh
[ -f "$prepare" ] && . "$prepare" # what the connector has to know of a new system
tenant=$(docker compose exec -T api tracer tenant create --name Acme --namespace acme | grep -oE '[0-9a-f]{8}-[0-9a-f-]{27}' | head -1)
target() { echo "{\"tenant_id\": \"$tenant\", \"target\": \"$1\", \"base_url\": \"http://connector:8200\", \"token\": \"$CONNECTOR_TOKEN\"}"; }
CONNECTORS="[$(target erp), $(target wms)]"
docker compose up --detach --wait api worker connector
TRACER_TOKEN=$(docker compose exec -T api tracer token issue --tenant "$tenant" --name Trial --role admin)
export TRACER_TOKEN TRACER_URL=http://127.0.0.1:8002 CONNECTOR_URL=http://127.0.0.1:8200 ERP_URL=$erp
uv run --locked python -m "tests.connectors.$system"
