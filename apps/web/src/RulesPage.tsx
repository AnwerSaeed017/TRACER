import type { FormEvent } from "react";
import { call, type Policy } from "./api";
import type { PageProps } from "./App";
import { moment, words } from "./format";
import { useAction, useApi } from "./useApi";

export function RulesPage({ me }: PageProps) {
  const { data, error, set } = useApi<Policy>("/policy");
  const action = useAction();
  if (!data) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;
  const s = data.settings;
  const locked = me.role !== "admin";

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name)).trim();
    const changes = {
      dual_approval_above: text("dual") || null,
      approval_limits: { ...s.approval_limits, approver: text("approver") || null },
      default_penalty_per_day: text("penalty"),
      plan_valid_hours: Number(text("hours")),
      assumed_delay_days: Object.fromEntries(
        Object.keys(s.assumed_delay_days).map((k) => [k, Number(text(`delay-${k}`))]),
      ),
    };
    void action.run("save", async () => set(await call<Policy>("PATCH", "/policy", changes)));
  };
  const amount = (name: string, label: string, current: string | null, required = false) => (
    <label>
      {label} ({s.currency})
      <input
        name={name}
        type="number"
        min="0"
        step="0.01"
        placeholder="no limit"
        defaultValue={current ?? ""}
        required={required}
      />
    </label>
  );

  return (
    <main className="sheet page">
      <h1>Rules for plans and approvals</h1>
      <p className="lead">
        {data.version === 0
          ? "These are the built-in rules."
          : `Version ${data.version}, changed by ${data.changed_by} on ${moment(data.changed_at!)}.`}{" "}
        Every plan keeps the version it was made under.
      </p>
      <form key={data.version} onSubmit={save}>
        <fieldset disabled={locked} className="rules">
          <legend>Approvals</legend>
          {amount("approver", "An approver may approve up to", s.approval_limits.approver ?? null)}
          {amount("dual", "Two people must approve above", s.dual_approval_above)}
          <label>
            A plan can be approved for (hours)
            <input name="hours" type="number" min="1" max="720" defaultValue={s.plan_valid_hours} required />
          </label>
        </fieldset>
        <fieldset disabled={locked} className="rules">
          <legend>When a report does not say how long it lasts, assume (days)</legend>
          {Object.entries(s.assumed_delay_days).map(([kind, days]) => (
            <label key={kind}>
              {words(kind)}
              <input name={`delay-${kind}`} type="number" min="0" max={s.horizon_days} defaultValue={days} required />
            </label>
          ))}
        </fieldset>
        <fieldset disabled={locked} className="rules">
          <legend>Costs</legend>
          {amount("penalty", "A late day costs, if the order does not say", s.default_penalty_per_day, true)}
        </fieldset>
        {locked ? (
          <p className="hint">Only an administrator can change these rules.</p>
        ) : (
          <button className="primary" disabled={action.busy !== null}>
            Save as version {data.version + 1}
          </button>
        )}
        {action.error && (
          <p className="problem" role="alert">
            {action.error}
          </p>
        )}
      </form>
      <section>
        <h2>Scenarios every option is tested against</h2>
        <table>
          <thead>
            <tr>
              <th scope="col">Scenario</th>
              <th scope="col">Weight</th>
              <th scope="col">Compared with the estimate</th>
            </tr>
          </thead>
          <tbody>
            {s.scenarios.map(([name, weight, days]) => (
              <tr key={name}>
                <th scope="row">{words(name)}</th>
                <td>{weight}%</td>
                <td>{days === 0 ? "as estimated" : `${Math.abs(days)} days ${days < 0 ? "shorter" : "longer"}`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </main>
  );
}
