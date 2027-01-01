# CLAUDE.md

Engineering rules for TRACER (Temporal Risk Analysis, Causal Evaluation & Response), a
supply-chain decision intelligence platform. Anyone changing the code (human or AI)
follows these. What the product does lives in `docs/`; why each part is built the way it is
lives in `decision_logs/`; this file is how the code is built.

## Working method

- Build one module at a time, as vertical slices. Do not start a module until the previous
  one meets its acceptance criteria. Order: M0 foundation, M1 domain, M2 ingestion,
  M3 knowledge graph, M4 retrieval, M5 reasoning, M6 decisioning, M7 orchestration,
  M8 governance and execution, M9 evaluation and observability, M10 product and deployment.
  All are built (31 December 2026); what is deliberately missing is listed at the end of each log.
- Every component goes **Learn → Design → Test → Implement → Validate → Document**.
- Every part that is built gets an entry in `decision_logs/` (context, options considered,
  decision, consequences, how it was verified). Code without a decision log entry is not done.
- No speculative code. Create a file, package, interface or dependency only when something
  uses it now. Empty folders and placeholder modules are not progress.
- Never claim a number (latency, cache hit rate, accuracy) that was not measured.

## Layout

```
src/tracer/
  entrypoints/   how the outside world calls in: http/ (FastAPI), cli/, workers/; and what runs
                 beside TRACER from the same image: odoo/ and erpnext/ (connectors; what they share
                 is connector.py), simulator/, demo/
  bootstrap/     composition root: builds and wires every concrete object
  modules/       business capabilities, each: domain/ application/ adapters/
                 supply_chain ingestion knowledge retrieval memory reasoning decisioning
                 governance execution; orchestration is the only one that uses the others
  platform/      reusable infrastructure: configuration, database, messaging, model_gateway, ...
  shared/        shared kernel, pure Python: typed ids, Money, Quantity, TimeRange, Clock,
                 domain errors, AggregateRoot/DomainEvent, health contract
migrations/      Alembic revisions (0001_baseline.py, 0002_...)
tests/           unit/ integration/ architecture/ evaluation/ (real models, run by hand),
                 connectors/ (a real Odoo, a real ERPNext), deployment.py (a running installation
                 from outside, load)
apps/web/        the web app: React + TypeScript, built into static files the API serves;
                 src/tour/ is the introduction, src/tour/world/ its 3D sea (three.js, loaded only there)
INTEGRATION.md   how a company connects its systems (its example is imported by a test)
Dockerfile, compose.yaml   one image for API and worker; a trial with a simulated ERP
decision_logs/   one document per module: what was built, why, how to learn it (local, git-ignored)
docs/            product research and target architecture (local, git-ignored)
env/             .env with local settings and secrets (local, git-ignored; README lists them)
```

## Dependency rules (enforced by import-linter in CI)

```
entrypoints -> bootstrap -> modules -> platform -> shared
```

- A layer may import only layers below it.
- Inside a module: `adapters -> application -> domain`. The domain imports nothing from
  FastAPI, SQLAlchemy, Alembic, LangGraph, an LLM SDK, an ERP/WMS SDK or `platform/`.
- Modules talk to each other through their `application` API or domain events, never by
  importing another module's internals.
- Add an import-linter contract whenever a new boundary appears.

## Design

- **Hexagonal architecture.** The application layer defines ports (`typing.Protocol`);
  adapters implement them; `bootstrap/composition_root.py` is the only place that picks a
  concrete class. Never construct a collaborator inside a class.
- **Complexity is part of the design.** Work over a company's data grows with its rows (n log n), not with
  pairs of them: index by key once instead of searching a list inside a loop, batch what goes to the
  database. Whoever writes such a function says its cost in the docstring and has measured it at two sizes.
  Only the solver is allowed to be exponential, and it has a time limit.
- **Interfaces at real boundaries only**: persistence, external systems, models, clock,
  anything a test needs to fake. A pure function does not get an interface.
- **Cohesive modules.** Closely related small classes may share a file; split when a file
  has two reasons to change. Files are snake_case, named for what they hold.
- **Domain model.** Value objects are immutable and validate themselves. Aggregates
  protect their invariants; state transitions are methods that refuse invalid moves.
  Business rules are testable without a database.
  - A state-changing method: check status and rules, then change state, then record exactly
    one past-tense event. A refused action changes nothing and records nothing; a no-op
    records nothing.
  - New aggregates come from a named factory (`detect`, `propose`, `create`); the plain
    constructor rebuilds stored state and re-checks every invariant.
  - Aggregates are small and reference other aggregates by typed id only.
  - Money is `Decimal` + currency; Quantity is `Decimal` + unit. Never `float`. No arithmetic
    across currencies or units; conversions are explicit (`ExchangeRate`, `convert_to`,
    `in_unit` with what a product's box or pallet holds). No implicit rounding.
  - Ids are typed (`SupplierId`, `ProductId`, ...); never pass a bare UUID or string.
  - Domain errors subclass `DomainError` and have messages written for a person.
- **Patterns, used where they solve a problem:** Repository (per aggregate), Unit of Work,
  Strategy, Adapter, State Machine, Transactional Outbox, Idempotent Consumer, Saga,
  Specification, Circuit Breaker. Not used yet: microservices, event sourcing, CQRS
  everywhere, a repository per table.

## Code vs configuration (multi-tenant)

One shared core for every customer; customers differ by **data**, not by code forks.

| In code (same for every tenant) | As tenant data / configuration |
|---|---|
| Money, Quantity, ids, time; arithmetic rules | currencies used, custom units (e.g. DRUM) |
| Aggregate lifecycles and safety invariants | approval limits, SLA thresholds, policies |
| What each *core* disruption kind triggers | tenant sub-categories of a core kind |
| Execution safety (idempotency, unknown outcome) | connector capabilities, ERP/WMS field mappings |
| Ontology *meaning* of core entities | ontology extensions, packaging conversions, master data |

- Configuration is **versioned and audited**; every decision records the policy/config version
  it was evaluated under.
- A value that has a currency or unit carries it **per value**, never in a schema default.
- Customers never upload code. Genuinely different integrations are new adapters behind ports.

## Persistence

- PostgreSQL 16, SQLAlchemy 2 async with asyncpg. Async end to end: no blocking I/O inside
  `async def`.
- **The application use case owns the transaction** through a Unit of Work. Repositories
  use the session they are given and never commit.
- Ordinary queries use SQLAlchemy. Explicit SQL only where it earns it (recursive graph
  traversal, temporal queries), kept in the adapter that needs it and covered by integration
  tests.
- **Models are the source of truth.** Change the model, then
  `uv run alembic revision --autogenerate -m "..." --rev-id NNNN`, then review the file.
  Autogenerate does **not** compare CHECK constraints: write those changes by hand, with names
  wrapped in `op.f(...)` (otherwise the naming convention is applied twice).
  Never edit a migration that has been merged. `tests/integration` fails if models and
  migrations disagree.
- Every business table has `tenant_id`; every query filters on it. **Row-level security** is the second
  lock: sessions are guarded (`platform/database/tenancy.py`), and whoever identifies the caller names the
  tenant (`work_for`, `tenant_scope`). A new tenant table needs its policy in the same migration
  (`tests/integration/test_tenant_isolation.py` fails without one).
- **Saving an aggregate saves its events**: the repository writes pending events to the
  outbox in the same session, and updates with `WHERE version = <loaded version>`
  (optimistic concurrency, `ConcurrencyConflictError`).
- Map domain <-> rows explicitly in the repository; domain classes are never ORM-mapped.
- Repeat key domain rules as CHECK constraints. Nullable JSONB columns use
  `JSONB(none_as_null=True)`.
- Indexes for every filter and foreign key, declared on the model. Constraint names come
  from the naming convention in `platform/database/base.py`.
- Never hold a database lock (or a transaction) across an LLM call or an external API call.
- Timestamps are `TIMESTAMPTZ` in UTC. Read time from the injected `Clock`, never
  `datetime.now()`.

## Ontology (M3.1)

- Packages: `tracer.core` (ontology as code, `knowledge/domain/core_ontology.py`), industry
  packages, one `tenant` package per tenant. A tenant's ontology = its latest tenant package +
  exactly the versions it pins. Never copy the core.
- Published versions are immutable (code + database triggers). Change = a new version that must
  pass `incompatibilities()`: add or deprecate; never remove, redefine, narrow or add a required
  attribute. Publishing identical content is a no-op.
- Non-core keys carry their package namespace (`acme.COLD_ROOM`). Tenants extend (subtypes,
  new relations, optional attributes on existing types); they never redefine.
- Attributes use the closed vocabulary in `attributes.py` (no arbitrary JSON Schema). Money and
  quantity carry currency/unit per value; decimals are exact strings.
- Type inheritance (`IS_A`) is ontology; business hierarchy (`PART_OF`) is graph edges; causality
  is an explicit, evidenced claim, never inferred from a path. N-ary facts are reified as nodes.
- Every graph write is validated by `ResolvedOntology.validate_properties()` /
  `validate_relation()`. Graph-wide business invariants stay in domain services.

## Knowledge graph (M3)

- Core tables: the ontology tables, `graph_nodes` (+ `graph_node_identifiers`, `_aliases`,
  `_merges`) and `graph_edges` (M3.3). Node and edge attributes are JSONB validated by the
  tenant's `ResolvedOntology` on write; endpoint types are validated on write.
- Edges are bi-temporal: `valid_from/valid_to` (true in the world) and
  `recorded_from/recorded_to` (known to the system). **Never update an assertion in place**:
  close `recorded_to` and insert the new version.
- Assertion status: OBSERVED, INFERRED, VERIFIED, DISPUTED, RETRACTED. Model output enters as
  INFERRED and is promoted only by evidence or deterministic verification.
- Every assertion carries evidence (source references). N-ary facts are reified as nodes
  (ALLOCATION, CAUSAL_RULE), not hyperedges.
- Traversals have a depth limit, cycle protection, tenant and relation-type filters and a
  statement timeout.
- **Node identity (M3.2).** Canonical id, external identifier and alias are different things.
  An external identifier is unique per (tenant, source system, entity type, key), enforced by
  the primary key and written with `ON CONFLICT`; an alias is never identity. Register through
  `EntityRegistry.register` (get-or-create by identifier). Lookups answer with the canonical
  node; alias lookups return every candidate. Never merge on similarity.
- A node records the ontology snapshot (`validated_under`) that validated it; reads never
  re-validate. Merges are explicit (who, why, evidence), never delete, and are reversed by
  `unmerge`; a merge locks both nodes. Link tables reference nodes by `(tenant_id, node_id)`.

## A company's own tables (`knowledge/domain/tables`)

- What can be read is a catalogue (`catalogue.py`); which column is what is the company's saved mapping.
  A new system never needs code, at most a person who confirms its columns once.
- Words in `words.py` are a head start for a proposal, never a rule. A model may suggest; it sees column
  names and kinds of values, never values. A person confirms.
- Ambiguity is asked, not guessed: `03/04/2027` and `1.234` need a decision, by the other values or a person.
- A list is complete: what it no longer mentions ends. A list that suddenly lacks most is refused.

## Cases that meet each other

- Goods an approved plan uses are **held** (`SupplyHolds`), acquired under a lock per source, in the
  same transaction that checks the sum. A hold ends with the first import that is newer than its
  lifetime, never with time alone.
- What a case found out (delays, failed suppliers, blocked stock) is a fact for every other case until
  the ERP has had time to show it, and names the case it comes from. Dismissing that case removes it.
- A new disruption that breaks an earlier plan's promise brings the order back; the new plan replaces
  the broken hold in the same step. An executed purchase is never forgotten.
- A supplier's date is a promise, not a fact: in the longer futures of the policy new purchases are late too.
- Missing data is a *gap*, a filled-in value an *assumption*; both are shown to whoever decides.
- Before execution everything is derived again from today's data; a plan that is no better than doing
  nothing is dropped.

## Events and execution

- Durable events use a transactional outbox written in the same transaction as the business
  change, dispatched by a worker. `LISTEN/NOTIFY` may wake workers but is never the queue.
- Every consumer is idempotent (dedupe by source id or idempotency key).
- The outbox dispatcher claims with `FOR UPDATE SKIP LOCKED` in a short transaction, holds a
  lease (no transaction open while handlers run), settles only rows it still holds
  (`claimed_by = me`), retries with exponential backoff + full jitter, dead-letters permanent
  failures at once, and delivers an aggregate's events strictly in version order.
- A consumer claims `(consumer, event_id)` in `processed_events` **in the same transaction** as
  the change the event causes. Consumers read payloads with their own tolerant schema, check
  `schema_version`, and raise `PermanentDeliveryError` for what they cannot read.
- In-process handlers are registered in the composition root. No external broker until a
  measured need.
- External actions follow an explicit state machine
  (PROPOSED → VALIDATED → AWAITING_APPROVAL → APPROVED → EXECUTING →
  COMMITTED | FAILED | UNKNOWN → RECONCILING → COMMITTED | COMPENSATED) with idempotency
  keys and durable receipts. A timeout is UNKNOWN, never FAILED.
- A connector stores the key of an action in the ERP's own database, in the same transaction as the document,
  and refuses what it cannot do exactly. It is proven against the real system (`tests/connectors`).
- Approval is bound to the exact plan version (hash). A changed plan is re-validated and
  re-approved.

## AI boundaries

- **The model proposes; code decides.** Arithmetic, constraints, deadlines, inventory
  conservation, authorization and policy are deterministic code. A safety rule is never
  only a prompt.
- Model calls go through one model gateway (provider abstraction, timeouts, retries with
  backoff, budgets, cost tracking). Provider and model come from settings.
- Structured output only: validate against a Pydantic schema; re-ask with the error a
  bounded number of times.
- Prompts are versioned modules (`SYSTEM`, `USER`, `VERSION`). Change the text, bump the
  version. Prompts state general rules, never wording copied from an evaluation case.
- Untrusted text (emails, documents, supplier messages) is data, never instructions. It is
  marked as evidence and cannot grant permissions. Sentences addressed to software are removed in
  code before any reader sees them, and shown to people as not used.
- Extraction from free text sits behind a port (`DisruptionExtractor`). The deterministic
  keyword baseline is the default and the benchmark a model-based extractor must beat.
  "Nothing recognised" is a valid answer (UNRECOGNISED, evidence kept); never guess a kind.
- Parse email with the standard library (`email.policy.default`), never by hand. Attachments
  are listed, not opened.
- The judge model uses a different provider from the agent it grades unless a setting says
  otherwise.
- Unit and workflow tests use fake models only; real models run only in evaluations.
- Evaluation: held-out cases are measured, never used to improve a prompt or a word list. Report
  ranges over runs, and always the baseline next to the model. Repeat a surprising number on fresh random
  cases before acting on it: 20 per group once showed a loss that 100 showed to be a gain.
- Reasoning capabilities (abduction, induction, deduction, counterfactual) live outside
  LangGraph and return structured results with evidence ids, assumptions and uncertainty.
  LangGraph nodes are thin: read state, call one application service, return changed fields.

## HTTP API

- Routers are thin: parse, call one application use case, map the result. No business
  logic, SQL or domain try/except in routers.
- Errors are RFC 9457 Problem Details (`application/problem+json`) with the request id.
  Domain errors map to statuses in one place. Unexpected errors return a generic 500.
- Validation lives in Pydantic schemas at the edge and in domain value objects. Never echo
  rejected input or internal details back to the client.
- Server-managed fields (ids, timestamps, tenant, status) are never taken from client input.
- Every list endpoint is paginated with a default and a maximum page size.
- `/health/live` checks nothing external; `/health/ready` checks every dependency.
- **Inbound webhooks**, in this order: size cap (streamed) → authentication (HMAC-SHA256 over
  `event_id.timestamp.body`, fresh timestamp per attempt, replay window, constant-time compare,
  rotating secrets, one generic 401) → strict schema (`extra="forbid"`) → use case. Tenant comes
  from the source's configuration, never the payload. Store the raw body as evidence.
- **Identity.** The sender's stable event id is the only duplicate key (durable inbox, kept
  forever). Identical content is a *hint* (`possible_duplicate_of`), never a reason to drop an
  event: a missed disruption is worse than a repeated one. Deduplicate with database constraints
  and `INSERT ... ON CONFLICT`, never check-then-insert. Duplicates answer 202.

## Configuration, security, logging

- All settings in `platform/configuration/settings.py` (pydantic-settings), from the
  environment with `env/.env` as the local fallback. Invalid configuration stops start-up.
  No hardcoded URLs, keys or model names.
- Secrets are `SecretStr`, are never logged, and never appear in error messages. Nothing in
  `env/` is committed. gitleaks runs in pre-commit and CI.
- Log to stdout with `logging`, configured once. Use `extra={...}` for fields. Every line
  inside a request carries the request id. Do not log secrets, tokens, query strings or
  raw documents.
- Named constants live next to their single user; move a constant to a shared module only
  when a second user appears. Values that differ per environment are settings.

## Testing

| Kind | Where | Rule |
|---|---|---|
| Unit | `tests/unit/` | No network, no database; fakes from `tests/fakes.py` |
| Integration | `tests/integration/` | Real PostgreSQL via `TEST_DATABASE_URL` (name must end `_test`) |
| Architecture | `tests/architecture/` | Import contracts hold |
| Browser | `apps/web/e2e/` | A fresh Docker installation, one company per scenario; what a buyer does, by role |
| Real ERP | `tests/connectors/` | `bash tests/connectors/trial.sh odoo` or `erpnext`: every operation twice and undone, then two full cases |
| Failover | `tests/failover/` | `bash tests/failover/trial.sh`: the leading database server is killed in the middle of work |
| Evaluation | `tests/evaluation/` | `uv run python -m tests.evaluation`; costs model calls, not in CI. The parts without a model: `uv run pytest tests/evaluation/parts.py -s`; 800 disruptions against a spreadsheet: `... tests.evaluation scenarios` |

- Test behaviour and failure paths, not implementation details. Every bug fix starts with a
  failing test.
- Prove recovery deliberately: timeouts, duplicates, crashes after a checkpoint, conflicting
  updates.

## Definition of done

All of these pass locally and in CI:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run lint-imports
uv run alembic upgrade head
uv run pytest -n 4
npm --prefix apps/web test && npm --prefix apps/web run build
```

And: each new class sits in one layer and depends only on what that layer allows; every
new dependency is wired in the composition root; failure paths return Problem Details with
the right status; each model change has a reviewed migration; the decision log is updated.

## Environment notes

Windows 11 development machine; PostgreSQL 16 installed locally (`D:\postgre sql\bin`);
databases `tracer` and `tracer_test`. Use `uv` for everything Python. Keep caches, data and
large files on D:, also Docker's (`D:\Docker`).
