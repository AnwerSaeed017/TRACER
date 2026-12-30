import { useEffect, useRef, useState, type FormEvent } from "react";
import { call, type Node, type UnreadEmail } from "../api";
import { words } from "../format";
import { useAction } from "../useApi";

const KINDS = [
  "shipment_delay",
  "port_congestion",
  "supplier_failure",
  "capacity_shortage",
  "quality_issue",
  "other",
];
/** Where the report format keeps each kind of thing. */
const LISTS: Record<string, string> = {
  SUPPLIER: "suppliers",
  SHIPMENT: "shipments",
  PRODUCT: "products",
  CUSTOMER_ORDER: "customer_orders",
  PORT: "ports",
  CARRIER: "carriers",
  WAREHOUSE: "facilities",
  FACTORY: "facilities",
};

export function ReportForm(props: { email?: UnreadEmail; onClose: () => void; onSent: () => void }) {
  const { busy, error, run } = useAction();
  const [affected, setAffected] = useState<Node[]>([]);
  const [found, setFound] = useState<Node[] | null>(null);
  const [query, setQuery] = useState("");
  // One key per opened form: pressing the button twice reports once.
  const key = useRef(crypto.randomUUID());

  useEffect(() => {
    if (query.trim().length < 2) return setFound(null);
    let current = true;
    const timer = setTimeout(async () => {
      const q = encodeURIComponent(query.trim());
      const page = await call<{ items: Node[] }>("GET", `/graph/nodes?q=${q}`).catch(() => null);
      if (current) setFound(page && page.items.filter((n) => n.type in LISTS));
    }, 180);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [query]);
  const add = (node: Node) => {
    setAffected((old) => [...old.filter((a) => a.id !== node.id), node]);
    setQuery("");
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const days = Number(form.get("days"));
    const now = Date.now();
    const references: Record<string, string[]> = {};
    for (const node of affected) {
      const code = node.keys[0]?.split(":").slice(1).join(":") ?? node.label;
      (references[LISTS[node.type]!] ??= []).push(code);
    }
    void run("send", async () => {
      await call(
        "POST",
        props.email ? `/emails/${props.email.id}/report` : "/reports",
        {
          kind: form.get("kind"),
          summary: form.get("summary"),
          references,
          ...(days > 0 && {
            impact_start: new Date(now).toISOString(),
            impact_end: new Date(now + days * 86_400_000).toISOString(),
          }),
        },
        { "Idempotency-Key": key.current },
      );
      props.onSent();
      props.onClose();
    });
  };

  return (
    <main className="sheet page">
      <form className="report" onSubmit={submit}>
        <h1>Report a disruption</h1>
        {props.email ? (
          <blockquote>
            <strong>{props.email.title}</strong>
            <p>{props.email.text}</p>
          </blockquote>
        ) : (
          <p className="lead">For news that did not arrive by email or from a system, such as a call.</p>
        )}
        <label>
          What happened?
          <textarea
            name="summary"
            rows={3}
            required
            maxLength={2000}
            defaultValue={props.email?.title}
            placeholder="Crane breakdown at Port of Karachi, vessels wait"
          />
        </label>
        <label>
          Kind
          <select name="kind">
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {words(k)}
              </option>
            ))}
          </select>
        </label>
        <label>
          How many days will it last? Leave empty if nobody knows.
          <input name="days" type="number" min="1" max="365" />
        </label>
        <fieldset>
          <legend>What is affected?</legend>
          <div className="finder">
            <input
              aria-label="Code or name"
              placeholder="Code or name, such as SHIP-501"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  if (found?.[0]) add(found[0]);
                }
              }}
            />
          </div>
          {found?.length === 0 && <p className="hint">Nothing has this code or a similar name.</p>}
          <ul className="plain">
            {found?.map((n) => (
              <li key={n.id}>
                <button
                  type="button"
                  className="link"
                  onClick={() => add(n)}
                >
                  Add {n.label}
                </button>{" "}
                <span className="hint">{words(n.type)}</span>
              </li>
            ))}
          </ul>
          <ul className="chosen">
            {affected.map((n) => (
              <li key={n.id}>
                {n.label}, {words(n.type).toLowerCase()}{" "}
                <button
                  type="button"
                  className="quiet"
                  aria-label={`Remove ${n.label}`}
                  onClick={() => setAffected((old) => old.filter((a) => a.id !== n.id))}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        </fieldset>
        <div className="actions">
          <button className="primary" disabled={busy !== null}>
            Report disruption
          </button>
          <button type="button" className="quiet" onClick={props.onClose}>
            Cancel
          </button>
        </div>
        {error && (
          <p className="problem" role="alert">
            {error}
          </p>
        )}
      </form>
    </main>
  );
}
