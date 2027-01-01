import { useState } from "react";
import type { Amount, CasePage, CaseSummary, Me, Table, UnreadEmail } from "../api";
import type { OpenCases } from "../App";
import { stillNeeded } from "../data/mapping";
import { count, day, money, moment, timeLeft, words } from "../format";
import { useApi } from "../useApi";
import { Examples } from "./Examples";
import { byUrgency, headline, saving, standing } from "./needs";
import { UnreadEmails } from "./UnreadEmails";

/** Every case: until when to decide, what it costs if nobody acts, and what its plan saves. */
export function Overview(props: { me: Me; open: OpenCases; onReport: (email?: UnreadEmail) => void }) {
  const [show, setShow] = useState<"open" | "closed">("open");
  const [limit, setLimit] = useState(25);
  const closed = useApi<CasePage>(show === "closed" ? `/cases?show=closed&limit=${limit}` : null, 30);
  const unread = useApi<UnreadEmail[]>("/emails/unread", 30);
  const page = show === "open" ? props.open : closed;
  const cases = page.data && (show === "open" ? byUrgency(page.data.items) : page.data.items);
  const waiting = props.open.data?.items.filter((c) => c.needs).length;
  // A company that has just begun: without its lists no plan can be made.
  const tables = useApi<Table[]>(props.open.data?.items.length === 0 ? "/tables" : null);
  const needed = stillNeeded(tables.data ?? []);
  const working = (props.open.data?.items.length ?? 0) - (waiting ?? 0);

  return (
    <main className="overview">
      <header>
        <div>
          <h1>
            {waiting === undefined
              ? "Cases"
              : waiting === 0
                ? "Nothing needs you right now"
                : `${count(waiting, "case")} ${waiting === 1 ? "needs" : "need"} attention`}
          </h1>
          <p className="lead">
            {working > 0
              ? `${count(working, "more case")} ${working === 1 ? "is" : "are"} being worked on. This page updates by itself.`
              : "A case opens by itself when an email or a system reports a disruption."}
          </p>
        </div>
        {props.me.role !== "viewer" && (
          <button className="primary" onClick={() => props.onReport()}>
            Report a disruption
          </button>
        )}
      </header>
      {needed.length === 3 && (
        <section className="note first">
          <h2>{props.me.tenant} has no data here yet</h2>
          <p>
            See in a few minutes what TRACER does with one late delivery, or begin with your own orders right away.
          </p>
          <div className="actions">
            <a className="button primary" href="#/tour">
              See how it works
            </a>
            <a className="button" href="#/connect">
              Connect your systems
            </a>
          </div>
        </section>
      )}
      {needed.length > 0 && needed.length < 3 && (
        <p className="note">
          Plans need your {needed.map((t) => t.label.toLowerCase()).join(", ")}.{" "}
          <a href="#/data">Bring your lists</a>
        </p>
      )}
      {props.me.role !== "viewer" && (
        <UnreadEmails emails={unread.data ?? []} onReport={props.onReport} onChanged={unread.reload} />
      )}
      <div className="filters">
        <div className="bar" role="group" aria-label="Which cases">
          {(["open", "closed"] as const).map((s) => (
            <button key={s} aria-pressed={s === show} onClick={() => setShow(s)}>
              {words(s)}
            </button>
          ))}
        </div>
      </div>
      {page.error && <p className="problem">{page.error}</p>}
      {!cases && !page.error && <Waiting rows={4} />}
      {cases?.length === 0 && (
        <p>{show === "open" ? "There is no open case." : "No case has been closed yet."}</p>
      )}
      {cases && cases.length > 0 && <Queue cases={cases} />}
      {props.me.demo && props.me.role !== "viewer" && (
        <Examples onReported={props.open.reload} />
      )}
      {show === "closed" && closed.data?.next_cursor && limit < 100 && (
        <button onClick={() => setLimit(limit + 25)}>Show more</button>
      )}
      {show === "open" && page.data?.next_cursor && (
        <p className="hint">These are the 100 newest open cases. Find an older one with Ctrl K.</p>
      )}
    </main>
  );
}

const SORTS = {
  deadline: null, // the order they come in: byUrgency
  late: (c: CaseSummary) => c.late_orders ?? 0,
  cost: (c: CaseSummary) => Number(c.if_nothing?.amount ?? 0),
  spend: (c: CaseSummary) => Number(c.spend?.amount ?? 0),
  saving,
};
type Sort = keyof typeof SORTS;

function Queue({ cases }: { cases: CaseSummary[] }) {
  const [sort, setSort] = useState<Sort>("deadline");
  const by = SORTS[sort];
  const rows = by ? [...cases].sort((a, b) => by(b) - by(a)) : cases;
  const most = Math.max(1, ...cases.flatMap((c) => [SORTS.cost(c), Number(c.with_plan?.amount ?? 0)]));
  const head = (key: Sort, label: string) => (
    <th scope="col" aria-sort={sort === key ? (by ? "descending" : "ascending") : undefined}>
      <button onClick={() => setSort(key)}>{label}</button>
    </th>
  );
  return (
    <table className="risks">
      <thead>
        <tr>
          {head("deadline", "Decide within")}
          <th scope="col">Case</th>
          {head("late", "Late orders")}
          {head("cost", "If nobody acts")}
          {head("spend", "Spend now")}
          {head("saving", "Saves")}
          <th scope="col" className="chart">
            <i className="swatch late" /> nobody acts <i className="swatch plan" /> with the plan
          </th>
          <th scope="col">Next</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((c) => (
          <Risk key={c.id} of={c} most={most} />
        ))}
      </tbody>
    </table>
  );
}

function Risk({ of: c, most }: { of: CaseSummary; most: number }) {
  const width = (amount: Amount) => ({ width: `${(Number(amount.amount) / most) * 100}%` });
  const acts = c.proposal !== null && c.proposal !== "do_nothing";
  return (
    <tr>
      <td className="deadline" title={c.decide_by ? `The plan works if it is approved by ${moment(c.decide_by)}` : undefined}>
        {c.decide_by && timeLeft(c.decide_by).replace(/ left$/, "")}
      </td>
      <th scope="row">
        <a href={`#/cases/${c.id}`}>{headline(c)}</a>
        <small>
          {words(c.kind)}, {day(c.detected_at)}
        </small>
      </th>
      <td data-label="Late orders">
        {c.late_orders ?? "?"}
        {acts && c.late_with_plan !== c.late_orders && ` → ${c.late_with_plan}`}
      </td>
      <td data-label="If nobody acts">{c.if_nothing ? money(c.if_nothing) : "not known yet"}</td>
      <td data-label="Spend now">{acts && c.spend && money(c.spend)}</td>
      <td data-label="Saves">
        {acts && c.if_nothing ? <b>{money({ ...c.if_nothing, amount: String(saving(c)) })}</b> : c.proposal && "acting costs more"}
      </td>
      <td className="chart" aria-hidden="true">
        {c.if_nothing && Number(c.if_nothing.amount) > 0 && <i className="late" style={width(c.if_nothing)} />}
        {acts && c.with_plan && <i className="plan" style={width(c.with_plan)} />}
      </td>
      <td className={c.needs ? "need" : undefined}>{standing(c)}</td>
    </tr>
  );
}

/** Holds the place of what is loading, so that nothing jumps. */
export function Waiting({ rows }: { rows: number }) {
  return (
    <div className="waiting" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <i key={i} />
      ))}
    </div>
  );
}
