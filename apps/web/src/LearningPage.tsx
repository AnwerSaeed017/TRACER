import type { Insights } from "./api";
import { count, day, words } from "./format";
import { useApi } from "./useApi";

const percent = (n: number) => `${Math.round(n * 100)}%`;

export function LearningPage() {
  const { data, error } = useApi<Insights>("/insights");
  if (!data) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;
  return (
    <main className="sheet page">
      <h1>
        {data.plans_finished === 0
          ? "No plan has been carried out yet"
          : `${data.plans_carried_out} of ${count(data.plans_finished, "plan")} carried out, ` +
            `${count(data.late_orders_avoided, "late order")} avoided`}
      </h1>
      <p className="lead">
        {data.deliveries.delivered === 0
          ? "Avoided orders are what the plans predicted. The outcome appears once your ERP reports deliveries."
          : `${data.deliveries.delivered} of ${count(data.deliveries.promised, "order")} in these plans ` +
            `${data.deliveries.delivered === 1 ? "has" : "have"} been delivered so far, ` +
            (data.deliveries.later_than_promised === 0
              ? "none later than its plan said."
              : `${data.deliveries.later_than_promised} later than its plan said.`)}
      </p>
      <section>
        <h2>What tends to work</h2>
        {data.patterns.length === 0 ? (
          <p>
            A pattern appears once the same action was used at least five times in similar cases.
          </p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">Situation</th>
                <th scope="col">Action</th>
                <th scope="col">Worked</th>
                <th scope="col">Safe to expect</th>
                <th scope="col">Without it</th>
                <th scope="col">Standing</th>
              </tr>
            </thead>
            <tbody>
              {data.patterns.map((p) => (
                <tr key={p.context + p.action}>
                  <th scope="row">{words(p.context.split(":")[1] ?? p.context)}</th>
                  <td>{words(p.action)}</td>
                  <td>
                    {p.succeeded} of {p.tried}
                  </td>
                  <td>at least {percent(p.at_least)}</td>
                  <td>{p.without_it === null ? "never tried" : percent(p.without_it)}</td>
                  <td>{p.status === "supported" ? "Holds in recent cases too" : "Not certain yet"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="hint">
          These are associations. People chose the actions, so they do not prove what caused success.
        </p>
      </section>
      {data.recent.length > 0 && (
        <section>
          <h2>Finished cases</h2>
          <ul className="finished">
            {data.recent.map((e) => (
              <li key={e.case_id}>
                <a href={`#/cases/${e.case_id}`}>
                  {words(e.kind)}, {day(e.happened_at)}
                </a>
                <p>{e.summary}</p>
                {e.delivered > 0 && (
                  <small className={e.later.length > 0 ? "wrong" : undefined}>
                    {e.delivered} of {count(e.promised, "order")} delivered
                    {e.later.length > 0 ? `; later than planned: ${e.later.join(", ")}` : ", as planned"}
                  </small>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  );
}
