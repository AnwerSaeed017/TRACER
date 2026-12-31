import { useState } from "react";
import type { PageProps } from "../App";
import type { UnreadEmail } from "../api";
import { day, words } from "../format";
import { CaseSheet } from "./CaseSheet";
import { byUrgency, headline, standing } from "./needs";
import { Overview } from "./Overview";
import { ReportForm } from "./ReportForm";

export function CasesPage({ id, me, open }: PageProps) {
  const [email, setEmail] = useState<UnreadEmail>();
  // The form has an address of its own, so that the menu and the browser's back button leave it.
  if (id === "report" && me.role !== "viewer")
    return <ReportForm email={email} onClose={() => (location.hash = "#/cases")} onSent={open.reload} />;
  if (!id || id === "report") {
    const report = (about?: UnreadEmail) => {
      setEmail(about);
      location.hash = "#/cases/report";
    };
    return <Overview me={me} open={open} onReport={report} />;
  }
  return (
    <div className="cases">
      <aside aria-label="Other cases">
        <a className="back" href="#/cases">
          All cases
        </a>
        <ul className="queue">
          {byUrgency(open.data?.items ?? []).map((c) => (
            <li key={c.id}>
              <a href={`#/cases/${c.id}`} aria-current={c.id === id ? "true" : undefined}>
                <strong>{headline(c)}</strong>
                <span>
                  {words(c.kind)}, {day(c.detected_at)}
                </span>
                <em className={c.needs ? "need" : undefined}>{standing(c)}</em>
              </a>
            </li>
          ))}
        </ul>
      </aside>
      <CaseSheet key={id} id={id} me={me} onDecided={open.reload} />
    </div>
  );
}
