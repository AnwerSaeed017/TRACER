# Connecting TRACER to a company's systems

For the team that runs the ERP, WMS and mail of a company that starts using TRACER. Nothing in
TRACER's code changes per customer: everything below is data, settings and a small service on your
side.

| Step | You provide | Typical source |
|---|---|---|
| 1. Tenant and people | names and roles | |
| 2. Master data | suppliers, shipments, stock, orders | a nightly or hourly ERP export |
| 3. News | emails or signed web requests | mailbox forwarding, carrier portal, TMS |
| 4. Actions | three HTTP calls TRACER can make | middleware in front of ERP and WMS |
| 5. Rules | approval limits, assumptions | operations and finance |

Steps 1 to 3 are enough to see impact, causes and plans. Without step 4 nothing can be carried out:
an approved plan stops and says which system is not connected. That is a good way to start.

## 1. Tenant and people

```bash
tracer tenant create --name "Acme" --namespace acme
tracer token issue --tenant <tenant id> --name "Petra" --role planner
```

| Role | May |
|---|---|
| `viewer` | read |
| `planner` | report disruptions, plan again, choose another option, dismiss a case |
| `approver` | also approve and turn down plans, up to the limit in the rules |
| `admin` | also import master data and change the rules |

A token is shown once, stored only as a hash, and used as `Authorization: Bearer <token>`.

**Single sign-on.** People can use their company account instead of a token, through any OpenID Connect
provider (Entra ID, Okta, Google Workspace, Keycloak). Register TRACER there as a web application with the
redirect address `https://<your TRACER>/` and set:

```bash
IDENTITY_PROVIDERS='[{"name": "acme", "label": "Acme", "tenant_id": "<tenant id>",
  "issuer": "https://login.example.com/acme", "client_id": "...", "client_secret": "...",
  "roles": {"supply-planners": "planner", "supply-leads": "approver"}}]'
```

`roles` maps groups of your directory to the roles above. Somebody in none of them does not get in. A
sign-in lasts 8 hours, so whoever leaves the company is out the next day at the latest. SAML is not
supported.

## 2. Master data

`tracer import file.json --tenant <id>`, or `POST /api/v1/master-data` with an admin's token. At most
20,000 rows of each kind per file; send several files if you have more.

```json
{
  "source_system": "erp",
  "entities": [
    {"type": "SUPPLIER", "key": "V-1001", "name": "Shenzhen Flow Systems", "aliases": ["SFS"]},
    {"type": "PRODUCT", "key": "P9", "name": "Pump P9", "attributes": {"unit_of_measure": "EACH"}},
    {"type": "WAREHOUSE", "key": "KHI", "name": "Karachi warehouse"},
    {"type": "PORT", "key": "PKKHI", "name": "Port of Karachi"},
    {"type": "SHIPMENT", "key": "80012", "name": "80012", "attributes": {
      "status": "in_transit",
      "planned_arrival": "2027-01-04T08:00:00Z",
      "expected_arrival": "2027-01-04T08:00:00Z",
      "expedite_cost": {"amount": "1800", "currency": "USD"}, "expedite_days_saved": 5}},
    {"type": "INVENTORY_LOT", "key": "L-77", "name": "L-77"},
    {"type": "CUSTOMER", "key": "C-5", "name": "City Hospital"},
    {"type": "CUSTOMER_ORDER", "key": "SO-4711", "name": "SO-4711", "attributes": {
      "status": "open", "promised_date": "2027-01-06T00:00:00Z",
      "late_penalty_per_day": {"amount": "500", "currency": "USD"}}}
  ],
  "relations": [
    {"type": "SUPPLIES", "from": {"type": "SUPPLIER", "key": "V-1001"},
     "to": {"type": "PRODUCT", "key": "P9"}, "attributes": {
      "unit_price": {"amount": "80", "currency": "USD"}, "lead_time_days": 30,
      "available_quantity": {"amount": "500", "unit": "EACH"},
      "minimum_order": {"amount": "100", "unit": "EACH"}}},
    {"type": "SENT_BY", "from": {"type": "SHIPMENT", "key": "80012"},
     "to": {"type": "SUPPLIER", "key": "V-1001"}},
    {"type": "PASSES_THROUGH", "from": {"type": "SHIPMENT", "key": "80012"},
     "to": {"type": "PORT", "key": "PKKHI"}},
    {"type": "DESTINED_FOR", "from": {"type": "SHIPMENT", "key": "80012"},
     "to": {"type": "WAREHOUSE", "key": "KHI"}},
    {"type": "CARRIES", "from": {"type": "SHIPMENT", "key": "80012"},
     "to": {"type": "PRODUCT", "key": "P9"},
     "attributes": {"quantity": {"amount": "120", "unit": "EACH"}}},
    {"type": "LOT_OF", "from": {"type": "INVENTORY_LOT", "key": "L-77"},
     "to": {"type": "PRODUCT", "key": "P9"},
     "attributes": {"quantity": {"amount": "30", "unit": "EACH"}}},
    {"type": "STORED_AT", "from": {"type": "INVENTORY_LOT", "key": "L-77"},
     "to": {"type": "WAREHOUSE", "key": "KHI"}},
    {"type": "PLACED_BY", "from": {"type": "CUSTOMER_ORDER", "key": "SO-4711"},
     "to": {"type": "CUSTOMER", "key": "C-5"}},
    {"type": "FULFILLED_FROM", "from": {"type": "CUSTOMER_ORDER", "key": "SO-4711"},
     "to": {"type": "WAREHOUSE", "key": "KHI"}},
    {"type": "REQUIRES", "from": {"type": "CUSTOMER_ORDER", "key": "SO-4711"},
     "to": {"type": "PRODUCT", "key": "P9"},
     "attributes": {"quantity": {"amount": "60", "unit": "EACH"}}}
  ]
}
```

- Keys are your own. `source_system` + type + key identifies a thing; the ERP and the WMS may use
  different keys for it.
- Send the current state as often as you like. What did not change is left alone; what changed gets
  a new version, and the old one stays readable. `"removed": true` on a relation ends it.
- A row that does not fit is refused with a sentence that says why; the others are imported.
- Amounts are text with a currency or a unit, never bare numbers. Times carry a time zone.
- Something missing does not stop planning. It is listed on the case ("no price, so buying there is
  not considered").
- When an order is delivered, send its `delivered_at`. *What worked* then compares what plans promised
  with what happened.
- `GET /api/v1/ontology` lists every type, relation and attribute, including your own extensions.

**Keep it fresh.** Before anything is carried out, a plan is checked again on the newest data, so an
old export leads to plans being refused or, worse, to stock that is no longer there. Hourly is a good
start. If the newest import is older than a plan may be, the case says how old the figures are. Goods an
approved plan uses stay reserved in TRACER until an import arrives that is at least 7 days younger than
the plan, so your ERP should have booked a confirmed operation by then.

## 3. News about disruptions

**Emails.** Forward the mailbox through any inbound-email service that can post the raw message to
`POST /webhooks/<source>/emails`. Your own codes and names are recognised as soon as they are in the master
data: "4500012345", "Shenzhen Flow", "Karachi port". A number needs at least five digits to count as a
code. An email in which no disruption is recognised is not thrown away: it is listed under *Cases* until
somebody turns it into a report or puts it aside.

**Structured reports** from a portal, TMS or carrier: `POST /webhooks/<source>/disruption-reports`.

Both are signed; [README.md](README.md#sending-a-webhook) describes the headers. **By phone:** anyone
with the planner role can use *Report* in the web app.

## 4. Carrying out approved plans

**Start without this.** As long as no system is connected, an approved plan is a list of what to enter
in your ERP. The goods are reserved in TRACER meanwhile, and the case closes when somebody confirms that
everything is done. So a trial needs nothing but an export and a mailbox.

**Then connect.** You build a small service (or a flow in your middleware) with three calls, and tell TRACER where it
is with the `CONNECTORS` setting: one address for `erp`, one for `wms`; they may be the same service.

| Call | Answer |
|---|---|
| `POST /operations`, header `Idempotency-Key`, body `{"operation", "payload"}` | 200 or 201 with `{"reference": "<your document number>"}` |
| `GET /operations/<key>` | 200 with the same reference, or 404 if you never applied it |
| `POST /operations/<key>/reversal` | 200 or 204 once it is undone |

| Operation | System | Payload besides `quantity` and `unit` |
|---|---|---|
| `reserve_stock`, `release_stock` | WMS | `product`, `lot`, `order` |
| `transfer_stock` | WMS | `product`, `lot`, `order`, `from_site`, `to_site` |
| `allocate_inbound`, `release_inbound` | ERP | `product`, `shipment`, `order` |
| `create_purchase_order` | ERP | `product`, `supplier`, `to_site` (where it is needed) |
| `expedite_shipment` | ERP | `shipment` (no quantity) |
| `notify_customer` | ERP | `order`, `new_date` (no quantity) |

Three rules make this safe:

1. **The same key is the same operation.** If a key arrives again, return the first answer and do
   nothing. Keep keys for at least 30 days.
2. **Say clearly what happened.** 4xx: it did not happen and will not. 429 or 503: it did not happen,
   try later. After anything else TRACER does not guess: it asks with `GET` before it does anything
   more.
3. **Undo what can be undone.** If a later action is refused, TRACER reverses the earlier ones.
   `create_purchase_order`, `expedite_shipment` and `notify_customer` are never reversed, so they are
   sent last.

Releasing something that was never allocated is a success, not an error.

`src/tracer/entrypoints/simulator/app.py` is a complete example, and can be told to misbehave
(`POST /faults`), which is the best way to try your own error handling. A slow ERP is fine: set
`CONNECTOR_TIMEOUT_SECONDS` up to 120.

### Odoo 18

This connector exists. It exports the master data and carries out all operations, and needs no add-on in
Odoo:

```bash
docker run --env-file odoo.env tracer \
  uvicorn --factory tracer.entrypoints.odoo.app:create_connector --host 0.0.0.0 --port 8200
```

`src/tracer/entrypoints/odoo/app.py` lists the settings. Point both `erp` and `wms` in `CONNECTORS` to it.

| TRACER | Odoo |
|---|---|
| shipment, expected arrival | receipt, scheduled date |
| reserve, release stock | reserved quantity of the delivery, with a note on it |
| allocate, release inbound | *Allocation* on the receipt |
| transfer, purchase | internal transfer, confirmed purchase order |
| expedite, tell the customer | a to-do for the person in charge |

Odoo has no field for what a supplier can deliver, what a transfer costs or what sending a receipt faster
costs. The first two are settings of the connector; expediting is not proposed. Deliveries in one step
only (not pick, pack, ship). `bash tests/odoo/trial.sh` starts a real Odoo and shows the whole way.

## 5. Rules

In the web app under *Rules*, or `PATCH /api/v1/policy`: how much an approver may approve, from which
amount two people must agree, how long a plan stays valid, what a late day costs if the order does not
say, how long a disruption is assumed to last if nobody knows, and the scenarios each plan is tested
against. Every change is a new version, and every plan records the version it was made under.

## Checklist before going live

- [ ] TLS in front of the API; the database is not reachable from outside.
- [ ] If TRACER does not own its database: the migrations create the role `tracer_tenant`, which needs
      `CREATEROLE` once. An application that logs in as somebody else: `GRANT tracer_tenant TO <login>`.
- [ ] Secrets come from your secret store as environment variables.
- [ ] Database backups are running, and a restore was tried. The database holds all state.
- [ ] A test disruption went through report, approval and execution in your ERP's test system.
- [ ] `/health/ready` is monitored, and somebody looks at *System* when events are waiting.
- [ ] If a language model is used: the provider may process your emails. Without one everything works,
      with simpler texts and keyword-based reading.

## Limits today

- Goods are planned in counted units; conversion between units (a pallet of 40) is not used in plans.
- No production planning: a late component does not delay the product it goes into.
- What cancelling a purchase costs is not known to TRACER; it says that the purchase stands.
- The keyword reader can be misled by text written to mislead it. It cannot do more than open a case: a
  person approves every plan.
- Emails are read in English.
