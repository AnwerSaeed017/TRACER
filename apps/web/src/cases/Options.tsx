import { useState, type FormEvent } from "react";
import { call, type Case, type Me } from "../api";
import { count, money, moment, strategy } from "../format";
import { useAction } from "../useApi";

type Props = {
  data: Case;
  me: Me;
  shown: string | null;
  onShow: (strategy: string) => void;
  onChanged: (next: Case) => void;
};

export function Options({ data, me, shown, onShow, onChanged }: Props) {
  const { busy, error, run } = useAction();
  const [changing, setChanging] = useState(false);
  const { items, computed_at, because } = data.analysis.options!;
  const proposed = data.analysis.proposal?.strategy;
  const open = data.status === "investigating" || data.status === "detected";
  const mayPlan = open && me.role !== "viewer";
  const other = items.find((o) => o.strategy === shown && o.strategy !== proposed);
  const post = (path: string, body: unknown) =>
    call<Case>("POST", `/cases/${data.id}/${path}`, body).then(onChanged);

  return (
    <section>
      <h2>What you can do</h2>
      <p className="hint">
        Calculated {moment(computed_at)}
        {because && `, because ${because}`}. Select a row to see its effect on the board.
      </p>
      <table className="options">
        <thead>
          <tr>
            <th scope="col">Option</th>
            <th scope="col">Spend now</th>
            <th scope="col">Late orders</th>
            <th scope="col">Expected total</th>
            <th scope="col">Worst case</th>
          </tr>
        </thead>
        <tbody>
          {items.map((o) => (
            <tr key={o.strategy} className={o.strategy === shown ? "shown" : undefined}>
              <th scope="row">
                <label>
                  <input
                    type="radio"
                    name="option"
                    checked={o.strategy === shown}
                    onChange={() => onShow(o.strategy)}
                  />
                  {strategy(o.strategy)}
                  {o.strategy === proposed && <em>proposed</em>}
                </label>
              </th>
              <td>{money(o.spend)}</td>
              <td>{o.likely.late_orders}</td>
              <td>{money(o.expected_total)}</td>
              <td>{money(o.worst_total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">
        Totals are spend plus late penalties, weighted over{" "}
        {items[0]?.scenarios.map((s) => `${s.name} (${s.percent}%)`).join(", ")}.
      </p>
      {mayPlan && (
        <div className="actions">
          {other && (
            <button
              disabled={busy !== null}
              onClick={() => void run("choose", () => post("choose", { strategy: other.strategy }))}
            >
              Propose “{strategy(other.strategy)}” instead
            </button>
          )}
          <button aria-expanded={changing} onClick={() => setChanging(!changing)}>
            Plan again
          </button>
        </div>
      )}
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
      {changing && mayPlan && (
        <LimitsForm
          data={data}
          busy={busy !== null}
          onPlan={(limits) =>
            void run("replan", () => post("replan", limits).then(() => setChanging(false)))
          }
        />
      )}
    </section>
  );
}

function LimitsForm(props: { data: Case; busy: boolean; onPlan: (limits: unknown) => void }) {
  const { options, situation, impact } = props.data.analysis;
  const limits = options!.limits;
  const currency = props.data.penalty?.currency ?? "";
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    props.onPlan({
      max_spend: String(form.get("max_spend")).trim() || null,
      excluded_suppliers: form.getAll("supplier"),
      protected_orders: form.getAll("order"),
    });
  };
  return (
    <form className="limits" onSubmit={submit}>
      <label>
        Spend at most ({currency})
        <input
          name="max_spend"
          type="number"
          min="0"
          step="0.01"
          placeholder="no limit"
          defaultValue={limits.max_spend?.amount}
        />
      </label>
      {situation && situation.suppliers.length > 0 && (
        <fieldset>
          <legend>Do not buy from</legend>
          {situation.suppliers.map((s) => (
            <label key={s.id}>
              <input
                type="checkbox"
                name="supplier"
                value={s.id}
                defaultChecked={limits.excluded_suppliers.includes(s.id)}
              />
              {s.label}
            </label>
          ))}
        </fieldset>
      )}
      <fieldset>
        <legend>Must not be late</legend>
        {impact?.orders.map((o) => (
          <label key={o.id}>
            <input
              type="checkbox"
              name="order"
              value={o.id}
              defaultChecked={limits.protected_orders.includes(o.id)}
            />
            {o.label}, {o.customer}
          </label>
        ))}
      </fieldset>
      <button className="primary" disabled={props.busy}>
        {props.busy ? "Planning" : "Plan with today’s data"}
      </button>
      <p className="hint">
        {count(impact?.orders.length ?? 0, "order")} and the stock behind them are read again first.
      </p>
    </form>
  );
}
