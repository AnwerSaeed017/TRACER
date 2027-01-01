import { useState, type FormEvent } from "react";
import { call, type Case, type Me, type Option } from "../api";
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

  const nothing = items.length === 1 && Number(items[0]!.worst_total.amount) === 0;
  if (nothing && !changing)
    return (
      <section>
        <h2>What you can do</h2>
        <p>
          Nothing is needed: also if it lasts longer than estimated, no order is late.{" "}
          {mayPlan && (
            <button className="link" onClick={() => setChanging(true)}>
              Plan again
            </button>
          )}
        </p>
      </section>
    );

  return (
    <section>
      <h2>What you can do</h2>
      <p className="hint">
        Calculated {moment(computed_at)}
        {because && `, because ${because}`}. Select a row to see its effect below.
      </p>
      <Comparison items={items} shown={shown} proposed={proposed} onShow={onShow} />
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

/** What each way out costs now, and what it leads to. Choosing a row shows its effect. */
export function Comparison(props: {
  items: Option[];
  shown: string | null;
  proposed: string | undefined;
  onShow: (strategy: string) => void;
}) {
  const { items, shown, proposed, onShow } = props;
  const most = Math.max(1, ...items.map((o) => Number(o.worst_total.amount)));
  return (
    <>
      <table className="options">
        <thead>
          <tr>
            <th scope="col">Option</th>
            <th scope="col">Spend now</th>
            <th scope="col">Late orders</th>
            <th scope="col">Expected total</th>
            <th scope="col">Worst case</th>
            <th scope="col" className="chart">
              <i className="swatch plan" /> spend <i className="swatch late" /> penalties{" "}
              <i className="whisker" /> worst
            </th>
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
              <td data-label="Spend now">
                {money(o.spend)}
                {saved(o) > 0 && <small className="saved">{money(o.saved!)} less to pay for what it cancels</small>}
              </td>
              <td data-label="Late orders">
                {o.likely.late_orders}
                {o.made_later && o.made_later.length > 0 && (
                  <small title={`Later than if nobody acts: ${o.made_later.join(", ")}`}>
                    {count(o.made_later.length, "order")} later than without it
                  </small>
                )}
              </td>
              <td data-label="Expected total">{money(o.expected_total)}</td>
              <td data-label="Worst case">{money(o.worst_total)}</td>
              <td className="chart" aria-hidden="true">
                <Range option={o} most={most} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">
        Totals are spend plus late penalties{items.some((o) => saved(o) > 0) && ", less what is cancelled"}, weighted over{" "}
        {items[0]?.scenarios.map((s) => `${s.name} (${s.percent}%)`).join(", ")}.
      </p>
    </>
  );
}

const saved = (o: Option) => Number(o.saved?.amount ?? 0);

/** Spend and expected penalties end to end, and how much worse it can get. For the eye only: the
 *  numbers are in the row. */
function Range({ option, most }: { option: Option; most: number }) {
  const at = (amount: number) => `${(Math.max(amount, 0) / most) * 100}%`;
  const spend = Number(option.spend.amount) - saved(option);
  const expected = Number(option.expected_total.amount);
  const worst = Number(option.worst_total.amount);
  return (
    <span className="range">
      <i className="plan" style={{ width: at(spend) }} />
      <i className="late" style={{ left: at(spend), width: at(expected - Math.max(spend, 0)) }} />
      <i className="whisker" style={{ left: at(expected), width: at(worst - Math.max(expected, 0)) }} />
    </span>
  );
}

function LimitsForm(props: { data: Case; busy: boolean; onPlan: (limits: unknown) => void }) {
  const { options, situation, impact } = props.data.analysis;
  const limits = options!.limits;
  const currency = props.data.if_nothing?.currency ?? "";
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
      <fieldset className="long">
        <legend>Must not become later than if nobody acts</legend>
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
