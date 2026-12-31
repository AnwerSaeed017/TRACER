#!/usr/bin/env bash
# The database server dies while people report and approve; the second one takes over:
#     bash tests/failover/trial.sh
# In production a managed database or Patroni notices the failure and promotes. Here the trial does it.
set -euo pipefail
cd "$(dirname "$0")/../.."
export COMPOSE_PROJECT_NAME=tracer-failover COMPOSE_FILE=compose.yaml:tests/failover/compose.yaml COMPOSE_PATH_SEPARATOR=:
export PUBLISHED_PORT=8003 POSTGRES_PASSWORD SIMULATOR_TOKEN CONNECTORS DEMO_TENANT= AGENT_LLM_PROVIDER=none
POSTGRES_PASSWORD=$(openssl rand -hex 24) SIMULATOR_TOKEN=$(openssl rand -hex 24)
tenant=0fa11000-0000-4000-8000-000000000001
target() { echo "{\"tenant_id\": \"$tenant\", \"target\": \"$1\", \"base_url\": \"http://simulator:8100\", \"token\": \"$SIMULATOR_TOKEN\"}"; }
CONNECTORS="[$(target erp), $(target wms)]"
trap 'docker compose --profile demo down --volumes >/dev/null 2>&1' EXIT
docker compose --profile demo down --volumes
docker compose --profile demo up --build --detach --wait --wait-timeout 300 --scale worker=2 api worker simulator standby
# From here on a change is confirmed only when both servers have it.
docker compose exec -T postgres psql -qU tracer -c "ALTER SYSTEM SET synchronous_standby_names = '*'" -c "SELECT pg_reload_conf()" >/dev/null
docker compose exec -T api tracer demo --tenant "$tenant"
TRACER_TOKEN=$(docker compose exec -T api tracer token issue --tenant "$tenant" --name Trial --role admin)
export TRACER_TOKEN TRACER_URL=http://127.0.0.1:$PUBLISHED_PORT
uv run --locked python -m tests.failover.trial
