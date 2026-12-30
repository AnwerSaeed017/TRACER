import type { Analysis, Option, OrderOutcome, Outcome } from "../api";
import { day, strategy } from "../format";
import { lateness, orderRows, timeScale } from "./scale";

type Shipments = NonNullable<Analysis["situation"]>["shipments"];

const later = (iso: string, days: number) =>
  new Date(Date.parse(iso) + days * 86_400_000).toISOString();

/** One time axis for everything: how far shipments slip, when orders are due, and when they can
 *  be completed, if nobody acts (magenta) and with the plan (blue). */
export function TimeBoard(props: { shipments: Shipments; impact: Outcome; plan: Option | null }) {
  const { shipments, impact, plan } = props;
  const rows = orderRows(impact, plan?.likely);
  const now = new Date().toISOString();
  const { at, ticks } = timeScale([
    now,
    ...shipments.flatMap((s) => [s.arrives_at, later(s.arrives_at, s.delay_days)]),
    ...rows.flatMap(({ order, planned }) =>
      [order.due_at, order.complete_at, planned?.complete_at].filter((d) => d != null),
    ),
  ]);
  const acts = plan !== null && plan.strategy !== "do_nothing";
  const left = (iso: string) => ({ left: `${at(iso)}%` });
  const between = (a: string, b: string) => ({ left: `${at(a)}%`, width: `${at(b) - at(a)}%` });

  const completion = (o: OrderOutcome, className: string) =>
    o.complete_at && (
      <>
        {o.late_days > 0 && (
          <i className={`span ${className}`} style={between(o.due_at, o.complete_at)} />
        )}
        <i className={`dot ${className}`} style={left(o.complete_at)} />
      </>
    );

  return (
    <figure className="board">
      <figcaption>
        <span className="key">
          <i className="tick" /> due
        </span>
        <span className="key">
          <i className="dot without" /> if nobody acts
        </span>
        {acts && (
          <span className="key">
            <i className="dot with" /> with “{strategy(plan.strategy)}”
          </span>
        )}
      </figcaption>
      <div className="rows">
        <div className="row axis" aria-hidden="true">
          <span />
          <div className="track">
            {ticks.map((t) => (
              <time key={t.iso} style={{ left: `${t.left}%` }}>
                {day(t.iso)}
              </time>
            ))}
          </div>
          <span />
        </div>
        {shipments.map((s) => {
          const arrives = later(s.arrives_at, s.delay_days);
          return (
            <div className="row" key={s.id} tabIndex={0}>
              <span className="name">{s.label}</span>
              <div className="track">
                <i className="dot planned" style={left(s.arrives_at)} />
                <i className="span without" style={between(s.arrives_at, arrives)} />
                <i className="dot without" style={left(arrives)} />
              </div>
              <span className="result">{s.delay_days} days later</span>
              <div className="tip" role="tooltip">
                <b>{day(arrives)}</b> expected now
                <br />
                <b>{day(s.arrives_at)}</b> planned
              </div>
            </div>
          );
        })}
        {rows.map(({ order, planned }) => (
          <div className="row order" key={order.id} tabIndex={0}>
            <span className="name">
              {order.label}
              <small>{order.customer.replace(/ \([^)]*\)$/, "")}</small>
            </span>
            <div className="track">
              <i className="tick" style={left(order.due_at)} />
              {completion(order, "without")}
              {acts && planned && completion(planned, "with")}
            </div>
            <span className="result">
              {lateness(order)}
              {acts && planned && <b>{lateness(planned)}</b>}
            </span>
            <div className="tip" role="tooltip">
              <b>{day(order.due_at)}</b> due
              <br />
              <b>{order.complete_at ? day(order.complete_at) : "never"}</b> if nobody acts:{" "}
              {order.because.join("; ")}
              {acts && planned && (
                <>
                  <br />
                  <b>{planned.complete_at ? day(planned.complete_at) : "never"}</b> with the plan:{" "}
                  {planned.because.join("; ")}
                </>
              )}
              {order.without_disruption ? (
                <>
                  <br />
                  It would be {order.without_disruption} days late even without this disruption.
                </>
              ) : null}
            </div>
          </div>
        ))}
        <div className="row grid" aria-hidden="true">
          <span />
          <div className="track">
            {ticks.map((t) => (
              <i key={t.iso} className="line" style={{ left: `${t.left}%` }} />
            ))}
            <i className="line now" style={left(now)}>
              <span>now</span>
            </i>
          </div>
          <span />
        </div>
      </div>
    </figure>
  );
}
