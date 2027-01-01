import { useRef, useState, type ReactNode } from "react";
import type { Analysis, Option } from "../api";
import { Comparison } from "../cases/Options";
import { SupplyPath } from "../cases/SupplyPath";
import { TimeBoard } from "../cases/TimeBoard";
import { count, day, money, strategy } from "../format";
import { useApi } from "../useApi";
import { SYSTEMS } from "./systems";

type Question = { delay_days: number; in_stock: number; max_spend: number | null; transfers: boolean };
type Answer = Required<Pick<Analysis, "situation" | "impact" | "options">> & { email: string };

const START: Question = { delay_days: 7, in_stock: 60, max_spend: null, transfers: true };
const ORDERS = 3;

/** An answer from the server for every question: nothing on this page is calculated here. The last
 *  one stays until the next is there. */
function useExample(question: Question, otherSupplier = true) {
  const asked = Object.entries({ ...question, other_supplier: otherSupplier }).filter(([, v]) => v !== null);
  const { data, error } = useApi<Answer>(`/example?${new URLSearchParams(asked.map(([k, v]) => [k, String(v)]))}`);
  const last = useRef<Answer>(undefined);
  if (data) last.current = data;
  return { answer: data ?? last.current, error };
}

const best = (answer: Answer): Option => answer.options.items[0]!;
const without = (answer: Answer): Option => answer.options.items.find((o) => o.strategy === "do_nothing")!;
const OTHER = "Delta Bearings";
const uses = (option: Option, supplier: string) => option.actions.some((a) => a.description.includes(supplier));
/** Telling customers is part of doing nothing as well. */
const acts = (option: Option) => option.actions.filter((a) => a.kind !== "notify_customer");

/** What TRACER is, on one late delivery that the visitor can change. */
export function TourPage() {
  const [question, setQuestion] = useState(START);
  const [chosen, setChosen] = useState<string | null>(null);
  const [approved, setApproved] = useState<string | null>(null);
  const second = useRef<HTMLLIElement>(null);
  const { answer, error } = useExample(question);
  const { answer: later } = useExample(question, false);
  if (!answer || !later) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;

  const change = (part: Partial<Question>) => {
    setQuestion({ ...question, ...part });
    setChosen(null);
    setApproved(null);
  };
  const option = answer.options.items.find((o) => o.strategy === chosen) ?? best(answer);
  const late = answer.impact.late_orders;
  const steps = acts(option);
  const signature = JSON.stringify(option.actions); // the approval is for exactly this plan

  return (
    <main className="tour">
      <p className="standing" role="status">
        <span>
          <b>Example company</b> Nothing here touches your data.
        </span>
        <span>
          If nobody acts <b className="late">{money(without(answer).expected_total)}</b>
        </span>
        <span>
          With the plan <b className="plan">{money(best(answer).expected_total)}</b>
        </span>
        <button className="quiet" onClick={() => change(START)}>
          Start over
        </button>
      </p>
      <ol className="course">
        <li>
          <div>
            <h1>
              <span>A supplier is late.</span> <span>Know what to do next.</span>
            </h1>
            <p className="lead">
              When a delivery does not come on time, TRACER finds out which of your customers that hits, works out
              the cheapest way to keep your promises, and enters it in your ERP once a person approves.
            </p>
            <Choice
              label="How late is this delivery?"
              options={[[2, "2 days"], [7, "7 days"], [14, "14 days"]]}
              value={question.delay_days}
              onChange={(delay_days) => change({ delay_days })}
            />
            <div className="actions">
              <button className="primary" onClick={() => second.current?.scrollIntoView({ behavior: smoothly() })}>
                See who it hits
              </button>
              <a className="button" href="#/connect">
                Connect your ERP
              </a>
            </div>
          </div>
          <Mail text={answer.email} days={question.delay_days} />
        </li>

        <li ref={second}>
          <div>
            <h2>{late === 0 ? "Nobody has to wait" : `${late} of ${ORDERS} customers would wait`}</h2>
            <p>
              The email does not say who needs the bearings. Your own records do: open purchases, stock, customer
              orders, and what a late day costs. TRACER follows the goods from one to the next.
            </p>
            <Choice
              label="Bearings in stock in Hamburg"
              options={[[0, "0"], [60, "60"], [200, "200"]]}
              value={question.in_stock}
              onChange={(in_stock) => change({ in_stock })}
            />
          </div>
          <SupplyPath analysis={answer} option={null} />
        </li>

        <li>
          <div>
            <h2>Every way out has a price</h2>
            <p>
              Use stock from another site, buy elsewhere, send it faster, or let somebody wait. TRACER searches the
              combinations and tests each one in three ways the delay could go, because nobody knows for certain.
            </p>
            <p>{inWords(option, without(answer))}</p>
            <Choice
              label="Spend at most"
              options={[[null, "no limit"], [500, "500 EUR"], [0, "nothing"]]}
              value={question.max_spend}
              onChange={(max_spend) => change({ max_spend })}
            />
            <label>
              <input
                type="checkbox"
                checked={question.transfers}
                onChange={(event) => change({ transfers: event.target.checked })}
              />
              Bremen may give some of its stock
            </label>
          </div>
          <div className="compared">
            <Comparison
              items={answer.options.items}
              shown={option.strategy}
              proposed={best(answer).strategy}
              onShow={setChosen}
            />
            <TimeBoard shipments={answer.situation.shipments} impact={answer.impact} plan={option} />
          </div>
        </li>

        <li>
          <div>
            <h2>Nothing happens before a person approves</h2>
            <p>
              The approval is for exactly these steps. Before they are carried out, TRACER looks at stock and orders
              again. If they no longer fit, it asks again instead of going ahead.
            </p>
            {option.decide_by && <p>This plan works if it is approved by {day(option.decide_by)}.</p>}
            {steps.length > 0 && (
              <div className="actions">
                <button className="primary" disabled={approved === signature} onClick={() => setApproved(signature)}>
                  {approved === signature ? "Approved" : "Approve this plan"}
                </button>
              </div>
            )}
          </div>
          <Steps option={option} approved={approved === signature} />
        </li>

        <li>
          <div>
            <h2>Then the other supplier cannot deliver either</h2>
            {uses(option, OTHER) ? (
              <p>
                {OTHER} writes the next morning. TRACER sees that an approved plan has lost its source, finds the best
                way from what is left, and brings it back to the person who decided.
              </p>
            ) : (
              <p>
                {OTHER} writes the next morning. The plan you chose does not need them, so it stays as it is and nobody
                is asked again. Choose another one above to see what happens when it does.
              </p>
            )}
          </div>
          <div className="twice">
            <Plan title="Approved yesterday" option={option} gone={OTHER} />
            {uses(option, OTHER) && <Plan title="Proposed today" option={best(later)} />}
          </div>
        </li>

        <li>
          <div>
            <h2>For companies that promise goods they have to wait for</h2>
            <p>
              Distributors, wholesalers and small manufacturers with an ERP, suppliers they depend on, and customers
              who count on a date. It does not forecast demand, negotiate with suppliers or replace your ERP.
            </p>
          </div>
          <table>
            <tbody>
              <tr>
                <th scope="row">Buyer or planner</th>
                <td>opens a case that has already been worked out, instead of looking through orders by hand</td>
              </tr>
              <tr>
                <th scope="row">Head of operations</th>
                <td>approves with the cost, the deadline and the reasons on one page</td>
              </tr>
              <tr>
                <th scope="row">Customer service</th>
                <td>knows who will wait and the new date before the customer asks</td>
              </tr>
              <tr>
                <th scope="row">IT</th>
                <td>runs it on its own server, lets it read first and write later</td>
              </tr>
            </tbody>
          </table>
        </li>

        <li>
          <div>
            <h2>Now with your own orders</h2>
            <p>
              Begin with reading only. Three lists are enough for the first answer: stock, open purchases and open
              customer orders. You see how every column was understood before anything is used.
            </p>
          </div>
          <ul className="systems">
            {Object.entries(SYSTEMS).map(([key, system]) => (
              <li key={key}>
                <a href={`#/connect/${key}`}>
                  <b>{system.name}</b>
                  <span>{system.way}</span>
                </a>
              </li>
            ))}
          </ul>
        </li>
      </ol>
    </main>
  );
}

const smoothly = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

/** What the selected way means, in one sentence. */
function inWords(option: Option, nothing: Option): string {
  const waits = option.likely.orders.filter((o) => o.late_days > 0).map((o) => o.customer);
  const who = waits.length === 0 ? "nobody has to wait" : `${waits.join(" and ")} ${waits.length === 1 ? "has" : "have"} to wait`;
  if (option.strategy === "do_nothing") return `If nobody acts, ${who}.`;
  const less = Number(nothing.expected_total.amount) - Number(option.expected_total.amount);
  return `“${strategy(option.strategy)}” means: you spend ${money(option.spend)}, ${who}, and on average it costs ${money({
    ...option.spend,
    amount: String(Math.abs(less)),
  })} ${less >= 0 ? "less" : "more"} than doing nothing.`;
}

function Choice<T extends number | null>(props: {
  label: string;
  options: [T, string][];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <fieldset>
      <legend>{props.label}</legend>
      <div className="bar">
        {props.options.map(([value, label]) => (
          <button key={label} aria-pressed={value === props.value} onClick={() => props.onChange(value)}>
            {label}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

function Mail({ text, days }: { text: string; days: number }) {
  const said = ["PO-1048", `${count(days, "day")} later`];
  return (
    <figure className="mail">
      <p className="hint">From Kyoto Bearings, this morning</p>
      <pre>
        {text.split(new RegExp(`(${said.join("|")})`)).map((part, i): ReactNode =>
          said.includes(part) ? <mark key={i}>{part}</mark> : part,
        )}
      </pre>
      <figcaption>
        Read from it: a shipment delay, purchase order PO-1048, {count(days, "day")}. What is marked is what it was
        read from.
      </figcaption>
    </figure>
  );
}

const DOCUMENTS: [RegExp, string][] = [
  [/^Transfer/, "Odoo: internal transfer. ERPNext: material request"],
  [/^Reserve/, "Odoo: reserved on the delivery. ERPNext: stock reservation entry"],
  [/^Allocate/, "Odoo: allocation on the receipt. ERPNext: task on the order"],
  [/^Buy/, "Odoo and ERPNext: confirmed purchase order"],
  [/^Expedite|^Tell/, "Odoo: to-do for the person in charge. ERPNext: task"],
];

function Steps({ option, approved }: { option: Option; approved: boolean }) {
  return (
    <div className="steps">
      <ol className="actionlist">
        {option.actions.map((a) => (
          <li key={a.description}>
            {a.description}
            {approved && <small>{DOCUMENTS.find(([begins]) => begins.test(a.description))?.[1]}</small>}
          </li>
        ))}
      </ol>
      {option.actions.length === 0 && <p>There is nothing to do.</p>}
      {approved && (
        <p className="note" role="status">
          With your ERP connected, these documents would exist now, each created once, with its number on the case. What
          can be undone is undone if a later step is refused. In this example nothing was sent anywhere.
        </p>
      )}
    </div>
  );
}

function Plan({ title, option, gone }: { title: string; option: Option; gone?: string }) {
  return (
    <section>
      <h3>{title}</h3>
      <p className="cost">{money(option.expected_total)}</p>
      <p className="hint">expected in total, {money(option.spend)} of it to spend now</p>
      <ol className="actionlist">
        {option.actions.map((a) => (
          <li key={a.description}>{gone && a.description.includes(gone) ? <s>{a.description}</s> : a.description}</li>
        ))}
      </ol>
    </section>
  );
}
