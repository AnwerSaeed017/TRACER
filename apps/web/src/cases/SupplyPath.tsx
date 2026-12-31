import { useState } from "react";
import type { Analysis, Option } from "../api";
import { count, strategy } from "../format";
import { supplyPath, type Link } from "./path";
import { lateness } from "./scale";

const ROW = 52;

const STATES: Record<Link["state"], string> = {
  late: "arrives too late",
  lost: "no longer from there",
  new: "new with the plan",
  kept: "as planned",
};

/** From what went wrong, over the goods it hits, to the customers who wait for them. */
export function SupplyPath({ analysis, option }: { analysis: Analysis; option: Option | null }) {
  const [chosen, setChosen] = useState<string | null>(null);
  const path = supplyPath(analysis, option);
  if (!path || path.links.length === 0) return null;
  const { sources, orders, links, hidden } = path;
  const height = Math.max(sources.length, orders.length) * ROW;
  const y = (i: number, of: number) => height / 2 + (i - (of - 1) / 2) * ROW;
  const sourceY = new Map(sources.map((s, i) => [s.id, y(i, sources.length)]));
  const orderY = new Map(orders.map((o, i) => [o.order.id, y(i, orders.length)]));
  const curve = (a: number, b: number) => `M0 ${a} C50 ${a} 50 ${b} 100 ${b}`;
  const cause = analysis.situation!.named[0]?.label ?? "The disruption";
  const related = links.filter((l) => l.source === chosen || l.order === chosen);
  const parts = sources.find((s) => s.id === chosen)?.parts ?? [];
  const dim = (l: Link) => chosen !== null && l.source !== chosen && l.order !== chosen;
  const label = (id: string) =>
    sources.find((s) => s.id === id)?.label ?? orders.find((o) => o.order.id === id)?.order.label;
  const press = (id: string) => ({
    "aria-pressed": id === chosen,
    onClick: () => setChosen(id === chosen ? null : id),
  });
  const states = [...new Set(links.map((l) => l.state))];

  return (
    <section>
      <h2>How it reaches your customers</h2>
      <figure className="path">
        <figcaption>
          {states.map((s) => (
            <span className="key" key={s}>
              <svg width="26" height="8" aria-hidden="true">
                <path className={s} d="M1 4 H25" />
              </svg>
              {STATES[s]}
            </span>
          ))}
        </figcaption>
        <div className="columns" style={{ height }}>
          <div className="column cause">
            <b>{cause}</b>
          </div>
          <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" aria-hidden="true">
            {sources
              .filter((s) => s.hit)
              .map((s) => (
                <path key={s.id} className="hits" d={curve(height / 2, sourceY.get(s.id)!)} />
              ))}
          </svg>
          <div className="column">
            {sources.map((s) => (
              <button key={s.id} className={s.hit ? "hit" : undefined} {...press(s.id)}>
                {s.label}
                {s.instead.length > 0 && <small>now with {s.instead.join(", ")}</small>}
              </button>
            ))}
          </div>
          <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" aria-hidden="true">
            {links.map((l) => (
              <path
                key={l.source + l.order}
                className={`${l.state} ${dim(l) ? "dim" : ""}`}
                d={curve(sourceY.get(l.source)!, orderY.get(l.order)!)}
              />
            ))}
          </svg>
          <div className="column">
            {orders.map(({ order, planned }) => {
              const now = option ? (planned ?? order) : order;
              return (
                <button key={order.id} {...press(order.id)}>
                  {order.label}
                  <small className={now.late_days > 0 ? "late" : undefined}>{lateness(now)}</small>
                </button>
              );
            })}
          </div>
        </div>
        <div className="reading" aria-live="polite">
          {chosen && related.length > 0 ? (
            <ul className="plain">
              {related.map((l) => (
                <li key={l.source + l.order}>
                  {l.goods} from {label(l.source)} for {label(l.order)}: {STATES[l.state]}
                </li>
              ))}
              {parts.length > 0 && <li>Made here from {parts.join(", ")}</li>}
            </ul>
          ) : (
            <p className="hint">
              {option && option.strategy !== "do_nothing"
                ? `Shown with “${strategy(option.strategy)}”. `
                : "Shown as it goes if nobody acts. "}
              Select a source or an order to see its goods.
              {hidden > 0 && ` ${count(hidden, "less affected order")} not shown.`}
            </p>
          )}
        </div>
      </figure>
    </section>
  );
}
