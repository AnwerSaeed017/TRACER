import { useEffect, useState } from "react";
import type { CaseSummary, Need } from "../api";
import type { PageProps } from "../App";
import { count, day, money, words } from "../format";
import { useApi } from "../useApi";
import { CaseSheet } from "./CaseSheet";
import { ReportForm } from "./ReportForm";

const NEEDS: Record<Need, string> = {
  decision: "Decide on the plan",
  attention: "Check an action that failed",
  new_plan: "Plan again",
  closing: "Close the case",
  by_hand: "Carry the plan out",
  help: "Restart: a step keeps failing",
};

type Page = { items: CaseSummary[]; next_cursor: string | null };

export function CasesPage({ id, me }: PageProps) {
  const [show, setShow] = useState<"open" | "closed">("open");
  const [limit, setLimit] = useState(25);
  const [reporting, setReporting] = useState(false);
  const queue = useApi<Page>(`/cases?show=${show}&limit=${limit}`, 5);
  const items = queue.data?.items;
  const first = items?.[0]?.id;

  useEffect(() => {
    if (!id && first) location.replace(`#/cases/${first}`);
  }, [id, first]);

  return (
    <div className="cases">
      <aside aria-label="Case queue">
        <div className="bar">
          {(["open", "closed"] as const).map((s) => (
            <button key={s} aria-pressed={s === show} onClick={() => setShow(s)}>
              {words(s)}
            </button>
          ))}
          {me.role !== "viewer" && <button onClick={() => setReporting(true)}>Report</button>}
        </div>
        {queue.error && <p className="problem">{queue.error}</p>}
        {items?.length === 0 && (
          <p className="hint">
            {show === "open"
              ? "No open cases. A case opens by itself when an email or a system reports a disruption."
              : "No closed cases yet."}
          </p>
        )}
        <ul className="queue">
          {items?.map((c) => (
            <li key={c.id}>
              <a href={`#/cases/${c.id}`} aria-current={c.id === id ? "true" : undefined}>
                <strong>{c.summary.split("\n")[0]}</strong>
                <span>
                  {words(c.kind)}, {day(c.detected_at)}
                </span>
                {c.late_orders !== null && c.penalty && show === "open" && (
                  <span>
                    {c.late_orders === 0
                      ? "No order is late"
                      : `${count(c.late_orders, "order")} late, ${money(c.penalty)}`}
                  </span>
                )}
                <em className={c.needs ? "need" : undefined}>
                  {c.needs
                    ? NEEDS[c.needs]
                    : c.status === "resolved" || c.status === "dismissed"
                      ? words(c.status)
                      : "Being worked on"}
                </em>
              </a>
            </li>
          ))}
        </ul>
        {queue.data?.next_cursor && limit < 100 && (
          <button className="quiet" onClick={() => setLimit(limit + 25)}>
            Show more
          </button>
        )}
      </aside>
      {reporting ? (
        <ReportForm onClose={() => setReporting(false)} onSent={queue.reload} />
      ) : id ? (
        <CaseSheet key={id} id={id} me={me} onDecided={queue.reload} />
      ) : (
        <main className="empty">
          {items?.length === 0 && <h1>Nothing needs you right now</h1>}
        </main>
      )}
    </div>
  );
}
