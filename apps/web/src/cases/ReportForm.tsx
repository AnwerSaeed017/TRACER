import { useRef, useState, type FormEvent } from "react";
import { call, type Node, type UnreadEmail } from "../api";
import { words } from "../format";
import { useAction } from "../useApi";
import { Affected, codeOf, LISTS } from "./Affected";

const KINDS = [
  "shipment_delay",
  "port_congestion",
  "supplier_failure",
  "capacity_shortage",
  "quality_issue",
  "other",
];

export function ReportForm(props: { email?: UnreadEmail; onClose: () => void; onSent: () => void }) {
  const { busy, error, run } = useAction();
  const [affected, setAffected] = useState<Node[]>([]);
  // One key per opened form: pressing the button twice reports once.
  const key = useRef(crypto.randomUUID());

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const days = Number(form.get("days"));
    const now = Date.now();
    const references: Record<string, string[]> = {};
    for (const node of affected) (references[LISTS[node.type]!] ??= []).push(codeOf(node));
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
        <Affected chosen={affected} onChange={setAffected} />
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
