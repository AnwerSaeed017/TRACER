import { useState, type FormEvent } from "react";
import { call, type Policy } from "./api";
import type { PageProps } from "./App";
import { moment, words } from "./format";
import { useAction, useApi } from "./useApi";

export function RulesPage({ me }: PageProps) {
  const { data, error, set } = useApi<Policy>("/policy");
  const action = useAction();
  const [chosen, setChosen] = useState<string | null>(null);
  if (!data) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;
  const s = data.settings;
  const locked = me.role !== "admin";

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name)).trim();
    const rates = form.getAll("rate-of").map((code, i) => [String(code).trim().toUpperCase(), String(form.getAll("rate")[i])]);
    const changes = {
      currency,
      time_zone: text("zone"),
      exchange_rates: Object.fromEntries(rates.filter(([code, rate]) => code && rate)),
      dual_approval_above: text("dual") || null,
      approval_limits: { ...s.approval_limits, approver: text("approver") || null },
      default_penalty_per_day: text("penalty"),
      plan_valid_hours: Number(text("hours")),
      assumed_delay_days: Object.fromEntries(
        Object.keys(s.assumed_delay_days).map((k) => [k, Number(text(`delay-${k}`))]),
      ),
      scenarios: s.scenarios.map(([name], i) => [
        name,
        ...["weight", "days", "purchase"].map((field) => Number(text(`${field}-${i}`))),
      ]),
    };
    void action.run("save", async () => set(await call<Policy>("PATCH", "/policy", changes)));
  };
  const currency = chosen ?? s.currency;
  const restate = currency !== s.currency; // 25,000 would silently mean something else
  const amount = (name: string, label: string, current: string | null, required = false) => (
    <label>
      {label} ({currency})
      <input
        key={String(restate)}
        name={name}
        type="number"
        min="0"
        step="0.01"
        placeholder={restate && current !== null ? `was ${current} ${s.currency}` : "no limit"}
        defaultValue={restate ? "" : (current ?? "")}
        required={required || (restate && current !== null)}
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
          <legend>Your company</legend>
          <label>
            Currency of all amounts
            <input
              name="currency"
              list="currencies"
              pattern="[A-Za-z]{3}"
              title="Three letters, such as PKR"
              value={currency}
              onChange={(event) => setChosen(event.target.value.toUpperCase())}
              required
            />
            <Names id="currencies" of="currency" />
          </label>
          <label>
            Time zone of the days in your lists
            <input name="zone" list="zones" defaultValue={s.time_zone} required />
            <Names id="zones" of="timeZone" />
          </label>
          {restate && (
            <p className="note">Every amount below now counts in {currency}. Please state each one again.</p>
          )}
        </fieldset>
        <fieldset disabled={locked} className="rules">
          <legend>Other currencies you buy or sell in</legend>
          {[...Object.entries(s.exchange_rates), ["", ""]].map(([code, rate], i) => (
            <label key={code || i}>
              <span className="rate">
                1 <input name="rate-of" aria-label="Currency" list="currencies" pattern="[A-Za-z]{3}" defaultValue={code} /> =
                <input name="rate" aria-label={`Rate in ${currency}`} type="number" min="0" step="any" defaultValue={restate ? "" : rate} />{" "}
                {currency}
              </span>
            </label>
          ))}
        </fieldset>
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
        <fieldset disabled={locked} className="futures">
          <legend>Futures every plan is tested against</legend>
          <table>
            <thead>
              <tr>
                <th scope="col">Future</th>
                <th scope="col">Weight in %, 100 together</th>
                <th scope="col">Days the delay is longer</th>
                <th scope="col">Days a new purchase is late</th>
              </tr>
            </thead>
            <tbody>
              {s.scenarios.map(([name, weight, days, purchase], i) => (
                <tr key={name}>
                  <th scope="row">{words(name)}</th>
                  {(
                    [
                      ["weight", "weight", weight, 1, 100],
                      ["days", "days longer", days, -365, 365],
                      ["purchase", "days a purchase is late", purchase, 0, 365],
                    ] as const
                  ).map(([field, label, value, min, max]) => (
                    <td key={field}>
                      <input
                        name={`${field}-${i}`}
                        aria-label={`${words(name)}: ${label}`}
                        type="number"
                        min={min}
                        max={max}
                        defaultValue={value}
                        required
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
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
    </main>
  );
}

/** What the browser knows, to choose from while typing. */
function Names({ id, of }: { id: string; of: "currency" | "timeZone" }) {
  return (
    <datalist id={id}>
      {Intl.supportedValuesOf(of).map((name) => (
        <option key={name} value={name} />
      ))}
    </datalist>
  );
}
