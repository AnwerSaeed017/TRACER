# TRACER

**Temporal Risk Analysis, Causal Evaluation & Response**: a supply-chain decision
intelligence platform.

When a supplier disruption arrives, TRACER resolves which suppliers, shipments, products and
customer orders it touches, investigates likely causes against evidence, simulates recovery
options, verifies them against business rules, asks an authorised person to approve, executes
through the existing ERP/WMS and confirms the result.

![](.github/case.png)

## What it does

1. **Reads** a disruption from an email, a signed web request or a phone note, and keeps the original.
2. **Finds what it touches** in a knowledge graph of your suppliers, shipments, stock and orders, where
   every fact has a source and a history.
3. **Explains why**, by weighing quoted evidence for and against each possible cause. "Not
   established" is an answer.
4. **Plans** with a constraint solver: move stock, buy elsewhere, make more, expedite, call off a late
   purchase or a part of it. A few options, each tested against several futures, in which the delay lasts
   longer and a new supplier is late too, and recalculated by independent code before anyone sees it. A
   late component delays what is made from it, and a machine makes one thing at a time.
5. **Asks** a person who is allowed to decide, for exactly this plan.
6. **Carries it out** in the ERP and WMS once, also when an answer gets lost, and undoes it if a step
   is refused. Connectors for Odoo 18 and ERPNext 15 are included; without one, the case is a list of
   what to enter.
7. **Remembers** how it went, for the next similar case.

A language model is optional. It reads signals from text and writes the summary; it never calculates,
decides or sends anything, and its text is shown only if its numbers and sources check out.

A company starts with the lists its own system exports, in its own language; the page *Data* works out
which column is what, and a person confirms it. [INTEGRATION.md](INTEGRATION.md) maps the whole way, from
the first list to documents written in the ERP.

## Try it

```bash
# with Docker
export POSTGRES_PASSWORD=choose-one SIMULATOR_TOKEN=choose-another
export DEMO_TENANT=7f0c1d4e-0000-4000-8000-000000000001   # no sign-in needed; invented data only
export CONNECTORS='[
  {"tenant_id": "7f0c1d4e-0000-4000-8000-000000000001", "target": "erp", "base_url": "http://simulator:8100", "token": "choose-another"},
  {"tenant_id": "7f0c1d4e-0000-4000-8000-000000000001", "target": "wms", "base_url": "http://simulator:8100", "token": "choose-another"}]'
docker compose --profile demo up --build --detach
```

Open <http://127.0.0.1:8000>. Whoever is new there sees the introduction first: a voyage past one late
delivery that the visitor can change, calculated by the real planner, and then the way to connect one's own
ERP. Behind *Sign in*, look around as *Approver* and let something happen to the demo company. Its ERP and
WMS are simulated.

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- PostgreSQL 16 with two databases: `tracer` and `tracer_test`
- Node 22, to build the web app

## Setup

```bash
uv sync                                  # create .venv and install locked dependencies
# create env/.env (git-ignored) with at least DATABASE_URL, see Configuration
uv run alembic upgrade head              # migrate the database
uv run tracer ontology publish-core      # the shared vocabulary
npm --prefix apps/web ci && npm --prefix apps/web run build   # the web app, served by the API
uv run tracer demo                       # optional: a demo company
uv run pre-commit install                # run the quality checks before every commit
```

## Configuration

Settings are read from environment variables, falling back to `env/.env` (never committed).
Invalid values stop start-up with a message naming the setting.

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | required | `postgresql+asyncpg://user:password@host:5432/tracer`; encrypted with `?ssl=require`; several servers, of which one leads: `postgresql+asyncpg://user:password@/tracer?host=db1:5432&host=db2:5432&target_session_attrs=read-write` |
| `TEST_DATABASE_URL` | unset | integration tests only; database name must end in `_test` |
| `ENVIRONMENT` | `development` | `development`, `test` or `production` (hides `/docs`) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LOG_FORMAT` | `json` | `json` or `console` |
| `HTTP_HOST` / `HTTP_PORT` | `127.0.0.1` / `8000` | |
| `DATABASE_POOL_SIZE` | `5` | 1 to 50 |
| `DATABASE_CONNECT_TIMEOUT_SECONDS` | `5` | |
| `DATABASE_STATEMENT_TIMEOUT_MS` | `5000` | enforced by PostgreSQL on every connection |
| `READINESS_TIMEOUT_SECONDS` | `3` | per health check |
| `OUTBOX_BATCH_SIZE` | `50` | events claimed per worker pass |
| `OUTBOX_LEASE_SECONDS` | `30` | a claimed event is reclaimable after this if its worker died |
| `OUTBOX_MAX_ATTEMPTS` | `10` | then the event is dead-lettered |
| `OUTBOX_BACKOFF_BASE_SECONDS` / `_MAX_SECONDS` | `1` / `300` | exponential backoff with full jitter |
| `OUTBOX_POLL_INTERVAL_SECONDS` | `1` | idle wait between passes |
| `WEBHOOK_SOURCES` | `[]` | JSON list: `[{"name": "acme-portal", "tenant_id": "<uuid>", "secrets": ["<32+ chars>"]}]` |
| `WEBHOOK_TOLERANCE_SECONDS` | `300` | how old a signed timestamp may be (replay window) |
| `WEBHOOK_MAX_BODY_BYTES` | `262144` | larger bodies get 413 |
| `CONNECTORS` | `[]` | JSON list: `[{"tenant_id": "<uuid>", "target": "erp", "base_url": "https://...", "token": "..."}]`, target `erp` or `wms` |
| `CONNECTOR_TIMEOUT_SECONDS` | `20` | after this the outcome is unknown, and TRACER asks |
| `AGENT_LLM_PROVIDER` / `AGENT_LLM_MODEL` | `none` | `groq`, `gemini` or `ollama`; `none` runs without a model |
| `FALLBACK_LLM_PROVIDER` / `_MODEL` | `none` | used when the first does not answer |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `OLLAMA_BASE_URL` | unset | of the provider you chose |
| `LLM_TIMEOUT_SECONDS` / `LLM_DAILY_TOKEN_BUDGET` | `60` / `200000` | over budget: the deterministic way |
| `JUDGE_LLM_PROVIDER` / `_MODEL` | `none` | grades texts in the evaluation; another provider than the agent |
| `IDENTITY_PROVIDERS` | `[]` | single sign-on, see [INTEGRATION.md](INTEGRATION.md#1-tenant-and-people) |
| `DEMO_TENANT` | unset | anybody who opens the page may use this tenant; invented data only |
| `PLANNER_TIME_LIMIT_SECONDS` | `15` | per case; then the best plan found so far is used |
| `WORKFLOW_CONCURRENCY` | `4` | cases one worker works on at once |
| `HTTP_PROCESSES` | `1` (compose: `2`) | one uses one CPU |
| `PUBLISHED_PORT` | `8000` | compose only |
| `WORKFLOW_POLL_INTERVAL_SECONDS` | `1` | idle wait of the worker between cases |
| `WEB_DIR` | `apps/web/dist` | the built web app |

## Run

```bash
uv run tracer serve                      # http://127.0.0.1:8000/docs
uv run tracer worker                     # deliver events and run cases (one or several)
uv run tracer outbox replay <event-id> --reason "..."   # retry a dead-lettered event (audited)
uv run tracer tenant create --name "Acme" --namespace acme
uv run tracer token issue --tenant <id> --name "Petra" --role planner
uv run tracer import master-data.json --tenant <id>
npm --prefix apps/web run dev            # the web app with live reload, against port 8000
```

The API stores events in a transactional outbox; the worker delivers them to consumers
(at least once, in order per aggregate, with retries and dead-lettering). A received
disruption report becomes a `DisruptionCase` once a worker has delivered it.

- `GET /health/live`: the process is up.
- `GET /health/ready`: the database is reachable and migrated to the latest revision.
- `POST /webhooks/{source}/disruption-reports`: a signed disruption report (see below).
- `POST /webhooks/{source}/emails`: a signed raw email (`Content-Type: message/rfc822`), as an
  inbound-email gateway delivers it. Same headers and signature as reports; the signed body is
  the whole MIME message. Answers `accepted` (a disruption was recognised), `unrecognised`
  (kept as evidence, no case) or `duplicate`.

### Sending a webhook

Each request carries three headers:

| Header | Value | On a retry |
|---|---|---|
| `X-Tracer-Event-Id` | your id for this event (1–64 of `A-Za-z0-9_:-`, no `.`) | **the same** |
| `X-Tracer-Timestamp` | Unix time in seconds when this attempt is sent | **new** |
| `X-Tracer-Signature` | `sha256=` + hex HMAC-SHA256 of `"<event id>.<timestamp>." + <raw body>` | **recomputed** |

Sign the exact bytes you send. Timestamps more than 5 minutes from TRACER's clock (either way)
are refused, so always re-sign when you retry. A source may have up to three active secrets,
which allows rotation without downtime.

Body:

```json
{
  "kind": "shipment_delay",
  "summary": "SHIP-501 delayed by 7 days",
  "impact_start": "2026-11-10T00:00:00Z",
  "impact_end": "2026-11-17T00:00:00Z",
  "references": {"suppliers": ["SUP-001"], "shipments": ["SHIP-501"]}
}
```

`kind` is one of `shipment_delay`, `supplier_failure`, `port_congestion`,
`capacity_shortage`, `quality_issue`, `other`. Unknown fields are rejected.
The answer is `202` once the report is durably stored, with `status` `accepted` or
`duplicate` (this event id was already received): stop retrying on either. Identical content
under a *new* event id is accepted as a new event. `401` means the source, event id, timestamp
or signature was not accepted.

## Check

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run lint-imports
uv run pytest -n 4                       # integration tests need TEST_DATABASE_URL
npm --prefix apps/web test
uv run python -m tests.evaluation        # how good the answers are; uses the configured models
uv run python -m tests.evaluation scenarios   # 800 disruptions against a careful spreadsheet; no model

# against running installations, with Docker; each starts from nothing
node apps/web/e2e/environment.mjs && docker compose --env-file apps/web/e2e/.env --profile demo \
  up --build --detach --wait api worker simulator keycloak && npm --prefix apps/web run e2e
bash tests/connectors/trial.sh odoo      # or erpnext: from the report to the documents in the ERP
uv run python -m tests.deployment load   # a large company and many readers; see the file
```

The last measurement is in [tests/evaluation/results.json](tests/evaluation/results.json). In 800 invented
disruptions of eight kinds, the average cost was 5,545 if nobody acts, 1,494 with a careful spreadsheet rule
and 1,096 with TRACER, which was cheaper than the spreadsheet in 401 cases, equal in 332 and dearer in 67.
These are simulations against a rule, not savings of a company and not a comparison with a person.

## Documentation

- [CLAUDE.md](CLAUDE.md): engineering rules for anyone (human or AI) changing the code.
