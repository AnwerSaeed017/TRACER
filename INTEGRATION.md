# Connecting TRACER to a company's systems

For the team that runs the ERP, WMS and mail of a company that starts using TRACER. Nothing in
TRACER's code changes per customer: everything below is data and settings.

```mermaid
flowchart LR
  subgraph company [Your systems]
    lists[Any ERP: exported lists]
    erp[Odoo or ERPNext]
    own[Your own middleware]
    mail[Mailbox, portal, carrier]
  end
  lists -- "by hand, then every night" --> tracer
  erp <-- "connector, every 15 minutes" --> tracer
  own <-- "JSON and three calls" --> tracer
  mail -- "emails, signed reports" --> tracer
  tracer[TRACER] -- "plan" --> person[A person approves]
  person -- "documents in the ERP, or a list of what to enter" --> company
```

## Which way in

| Your system | How your data comes in | How approved plans are carried out |
|---|---|---|
| Odoo 18, ERPNext 15 | the connector that comes with TRACER | the same connector |
| anything that exports lists: SAP, Dynamics, Oracle, NetSuite, Tally, Excel | lists as they are, in your language | by hand from the case; later through three calls |
| your own middleware | one JSON format | three calls |

The ways can be combined, for example stock from a WMS list and orders from Odoo. SAP and the other
systems in the second row were not tried themselves: their usual column names are known, and a person
confirms every column once. Expect to correct some: of 64 columns of Oracle, NetSuite and the Business Central API, which
were never used to improve the recognition, the word lists proposed 43 correctly and 11 wrongly.

The page *Connect your systems* in the web app leads an administrator through the same steps, and shows
which of them are done.

**What TRACER needs around it:** one image (API and worker) and one PostgreSQL 16, on your server or in your
cloud, on Linux, Windows or macOS with Docker. No message broker, no search engine, no graph database, and
no internet connection unless you choose a language model outside.

## The first days

| | Who | What | Needs |
|---|---|---|---|
| 1 | whoever runs TRACER | creates the company and a token for its administrator | section 1 |
| 2 | administrator | says in which currency and time zone the company works, and who may approve what | *Rules* |
| 3 | administrator | brings the first lists and confirms what each column is, or starts the connector | section 2 |
| 4 | planner | reports a real case from last month and compares the answer with what was done | nothing more |
| 5 | IT | lets the lists come every night, and forwards the mailbox | sections 2 and 3 |
| later | IT | lets TRACER write the documents | section 4 |

Three lists are enough for "who is hit, and how late?": **stock, open purchase orders, open customer
orders**. Every other one adds a way out, and the page *Data* says which.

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
| `admin` | also bring in data and change the rules |
| `connector` | for a program: bring in data, nothing else |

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

## 2. Your data

### Lists

In the web app under *Data*. Export the lists your people know, as Excel or CSV, and drop them there:
products, sites, suppliers, stock, purchase orders, customer orders, supplier prices, bills of
material, planned production, what else you could make, machines, reservations.

- Column names, dates, numbers and units stay as your system writes them: `Liefertermin`, `31.12.2026`,
  `1.234,50`, `ST`. TRACER proposes which column is what, from the names and from what is in them.
- You see the first lines as they were understood, and every line that cannot be used with the reason,
  before anything is imported.
- What you confirm is saved. The next file with these columns is read the same way.
- With a language model, column names nobody listed are recognised more often. It sees names of columns
  and what kind of values are in them, not the values. It only proposes.

**Every night.** Create a token under *Data*, and let a scheduled job send the same exports:

```bash
curl -X PUT -H "Authorization: Bearer $TRACER_TOKEN" --data-binary @stock.csv \
  https://<your TRACER>/api/v1/tables/erp/stock
```

A list is complete: what it does not mention any more is over. If a file suddenly lacks most of what is
known, it is refused, because that is usually a broken export. If it is right, add `?ends_most=true`.
A new column is ignored; a missing one that was confirmed is an error. Watch the answer of the job:
anything but 200 means that the old figures are still in use, and the case says how old they are.

### One JSON format

`POST /api/v1/master-data` with the token of a connector or an administrator, or `tracer import file.json
--tenant <id>`. At most 20,000 rows of each kind per file; send several files if you have more.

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
- `"complete": [{"type": "INVENTORY_LOT", "relations": ["LOT_OF", "STORED_AT"]}]` says that this file names
  everything there is of a type. What it leaves out is over.
- `GET /api/v1/ontology` lists every type, relation and attribute, including your own extensions.

**Boxes and pallets.** Give the product `box_contains` or `pallet_contains` (`{"amount": "24", "unit":
"EACH"}`). Stock, orders and prices may then be in either; plans count in the product's own unit. Without
it nothing is guessed: the line is left out and the case says why.

**Made here.** `PRODUCT --MADE_FROM--> PRODUCT` is the recipe, `PRODUCTION_ORDER` (`planned_start`,
`planned_finish`, `status`) with `PRODUCES`, `REQUIRES` and `MADE_AT` is what is planned, and `PRODUCT
--MADE_AT--> WAREHOUSE` (`days`, `available_quantity`, `cost_per_unit`) is what could be made besides. A
late component then delays what is made from it, and the orders that wait for that. With
`--OCCUPIES--> WORK_CENTER` from a production order or a product, what is late also waits until that
machine is free, and a plan can let work that is not urgent begin later. State the busiest machine of
each; `parallel` says how many productions it works on at the same time.

**Calling off a purchase** is proposed only if the shipment has both a `cancellation_fee` (0 is an answer)
and a `purchase_value`. Part of it, if every `CARRIES` states the `value` of its goods; `sold_in` says
that only whole boxes can be called off.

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

**Then connect.** For Odoo and ERPNext the service exists, see below. For anything else you build a small one (or a
flow in your middleware) with three calls. Tell TRACER where it is with the `CONNECTORS` setting: one address for `erp`, one for `wms`; they may be the same service.

| Call | Answer |
|---|---|
| `POST /operations`, header `Idempotency-Key`, body `{"operation", "payload"}` | 200 or 201 with `{"reference": "<your document number>"}` |
| `GET /operations/<key>` | 200 with the same reference, or 404 if you never applied it |
| `POST /operations/<key>/reversal` | 200 or 204 once it is undone |

| Operation | System | Payload besides `quantity` and `unit` |
|---|---|---|
| `reserve_stock`, `release_stock` | WMS | `product`, `lot`, for whom |
| `transfer_stock` | WMS | `product`, `lot`, for whom, `from_site`, `to_site` |
| `allocate_inbound`, `release_inbound` | ERP | `product`, `shipment` or `from_production`, for whom |
| `create_purchase_order` | ERP | `product`, `supplier`, `to_site` (where it is needed) |
| `create_production_order` | ERP | `product`, `to_site` (where it is made) |
| `reschedule_production` | ERP | `production`, `starts_at` (no quantity) |
| `cancel_purchase` | ERP | `shipment`; with `product` and `quantity` it is that part of it, without them all |
| `expedite_shipment` | ERP | `shipment` (no quantity) |
| `notify_customer` | ERP | `order`, `new_date` (no quantity) |

"For whom" is `order` for a customer order and `production` for a production order. A transfer without
either is for a production that the same plan starts.

Three rules make this safe:

1. **The same key is the same operation.** If a key arrives again, return the first answer and do
   nothing. Keep keys for at least 30 days.
2. **Say clearly what happened.** 4xx: it did not happen and will not. 429 or 503: it did not happen,
   try later. After anything else TRACER does not guess: it asks with `GET` before it does anything
   more.
3. **Undo what can be undone.** If a later action is refused, TRACER reverses the earlier ones.
   `create_purchase_order`, `create_production_order`, `cancel_purchase`, `expedite_shipment` and
   `notify_customer` are never reversed, so they are sent last.

Releasing something that was never allocated is a success, not an error.

`src/tracer/entrypoints/simulator/app.py` is a complete example, and can be told to misbehave
(`POST /faults`), which is the best way to try your own error handling. A slow ERP is fine: set
`CONNECTOR_TIMEOUT_SECONDS` up to 120.

### Odoo 18 and ERPNext 15

These connectors exist. Each exports the data and carries out all operations, from the same image:

```bash
docker run --env-file odoo.env tracer \
  uvicorn --factory tracer.entrypoints.odoo.app:create_connector --host 0.0.0.0 --port 8200
```

For ERPNext it is `tracer.entrypoints.erpnext.app:create_connector`. Point both `erp` and `wms` in
`CONNECTORS` to it, and give it a token of the role `connector`. The settings are listed at the top of
[connector.py](src/tracer/entrypoints/connector.py), [odoo/app.py](src/tracer/entrypoints/odoo/app.py) and
[erpnext/app.py](src/tracer/entrypoints/erpnext/app.py). `GET /export` of the connector shows what it would
send now; look at it before you give it an address to send to.

| TRACER | Odoo | ERPNext |
|---|---|---|
| shipment, expected arrival | receipt, scheduled date | what is left of a purchase order, per date and warehouse |
| reserve, release stock | reserved quantity of the delivery, with a note on it | stock reservation entry |
| give arriving goods to an order | *Allocation* on the receipt | a task on the order: ERPNext has no document for it |
| transfer | internal transfer | material request, for the warehouse to carry out |
| purchase, call off a purchase or a part of it | confirmed purchase order; cancelled order, smaller line and receipt | submitted purchase order; cancelled order, smaller line |
| make | confirmed manufacturing order | submitted work order |
| begin a production later | scheduled start | planned start; its job cards are a task for a person |
| machine | work center of the longest work order | workstation of the longest operation, its job capacity |
| expedite, tell the customer | a to-do for the person in charge | a task |

**What neither system has a field for** are settings of the connector: how much a supplier can deliver
(`ASSUMED_SUPPLY`), how much more you can make (`ASSUMED_PRODUCTION`), what calling off a purchase costs
(`CANCELLATION_PERCENT`), what a transfer costs. Left out, TRACER does not propose that way out and says so.

**Odoo:** needs no add-on. Deliveries in one step only (not pick, pack, ship); one company.
**ERPNext:** the connector adds one field to five document types when it first writes, so its user needs the
role System Manager once. *Enable Stock Reservation* has to be on. Every warehouse is a place of its own
unless `SAME_PLACE` says otherwise. One company per connector.

`bash tests/connectors/trial.sh odoo` (or `erpnext`) starts the real system beside a new TRACER, carries out
every operation twice, undoes it, and takes two disruptions from the report to the documents. With `down`
at the end it removes everything again.

## 5. Rules

In the web app under *Rules*, or `PATCH /api/v1/policy`: the currency and time zone of the company, how much an approver may approve, from which
amount two people must agree, how long a plan stays valid, what a late day costs if the order does not
say, how long a disruption is assumed to last if nobody knows, and the futures each plan is tested
against: their weights, how much longer the delay is in each, and how many days a new purchase comes later
than its supplier says. Every change is a new version, and every plan records the version it was made under.

## Checklist before going live

- [ ] TLS in front of the API; the database is not reachable from outside.
- [ ] If TRACER does not own its database: the migrations create the role `tracer_tenant`, which needs
      `CREATEROLE` once. An application that logs in as somebody else: `GRANT tracer_tenant TO <login>`.
- [ ] Secrets come from your secret store as environment variables.
- [ ] If the database must survive the loss of a server: list all its servers in `DATABASE_URL`, see
      [README.md](README.md#configuration). TRACER then finds the one that leads. Tried by killing the leading
      server in the middle of work (`bash tests/failover/trial.sh`): nothing was lost or done twice.
- [ ] Database backups are running, and a restore was tried. The database holds all state.
- [ ] A test disruption went through report, approval and execution in your ERP's test system.
- [ ] `/health/ready` is monitored, and somebody looks at *System* when events are waiting.
- [ ] If a language model is used: the provider may process your emails. Without one everything works,
      with simpler texts and keyword-based reading.

## Limits today

- Production: one machine per production, the busiest, and busy for as long as the production takes.
  Planned work can begin later, never earlier, and is not split. Shifts and holidays are not known.
- Plans count in one currency; other currencies need a rate in the rules.
- The keyword reader can be misled by text written to mislead it. It cannot do more than open a case: a
  person approves every plan.
- Without a language model, emails are read in English and eleven more languages: German, French,
  Spanish, Italian, Portuguese, Dutch, Polish, Turkish, Arabic, Chinese and Urdu. Of 88 emails that a
  model wrote in these languages it named the kind of 81; 4 of 22 harmless ones were taken for a problem.
