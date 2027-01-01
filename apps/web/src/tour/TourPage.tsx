import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Amount, Analysis, Option } from "../api";
import { count, day, money, strategy } from "../format";
import { useApi } from "../useApi";
import { SYSTEMS } from "./systems";
import { useWorld } from "./useWorld";
import type { Customer, Goods, View } from "./world/World";

type Question = { delay_days: number; in_stock: number; max_spend: number | null; transfers: boolean };
type Answer = Required<Pick<Analysis, "situation" | "impact" | "options">> & { email: string };

const START: Question = { delay_days: 7, in_stock: 60, max_spend: null, transfers: true };
const OTHER = "Delta Bearings";
const WHO: Record<string, Customer> = { "City Hospital": "hospital", "Lakeside Pumps": "pumps", "Harbour Works": "works" };
const CHAPTERS = ["Late", "Read", "Who waits", "Three futures", "Ways out", "Approve", "It changes", "Join"];
const [FUTURES, PLANS, APPROVE, CHANGES, JOIN] = [3, 4, 5, 6, 7];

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
const uses = (option: Option, supplier: string) => option.actions.some((a) => a.description.includes(supplier));
const less = (a: Amount, b: Amount): Amount => ({ ...a, amount: String(Number(a.amount) - Number(b.amount)) });
/** Telling customers is part of doing nothing as well. */
const acts = (option: Option) => option.actions.filter((a) => a.kind !== "notify_customer");

/** What TRACER is: a voyage past one late delivery, which the visitor can change. */
export function TourPage() {
  const [question, setQuestion] = useState(START);
  const [chosen, setChosen] = useState<string | null>(null);
  const [approved, setApproved] = useState<string | null>(null);
  const [today, setToday] = useState(0);
  const [chapter, setChapter] = useState(0);
  const [built, setBuilt] = useState(0);
  const page = useRef<HTMLElement>(null);
  const { answer, error } = useExample(question);
  const { answer: later } = useExample(question, false);

  const change = (part: Partial<Question>) => {
    setQuestion((old) => ({ ...old, ...part }));
    setChosen(null);
    setApproved(null);
  };
  const option = answer && (answer.options.items.find((o) => o.strategy === chosen) ?? best(answer));
  const signature = option && JSON.stringify(option.actions); // the approval is for exactly this plan
  const isApproved = approved !== null && approved === signature;
  // What is shown at the end is the new plan, if the one that was chosen has lost its source.
  const shown = option && later && chapter === CHANGES && uses(option, OTHER) ? best(later) : option;
  const view = answer && shown ? picture(question, answer, shown, chapter, isApproved, built) : null;
  const { canvas, world, state } = useWorld(view, page, {
    onDrag: (delay_days) => change({ delay_days }),
    onDay: setToday,
  });
  const go = (to: number) =>
    page.current?.querySelectorAll(".chapter")[to]?.scrollIntoView({ behavior: smoothly(), block: "center" });

  // How far somebody has read moves the camera; which part that is decides what it shows.
  const there = answer !== undefined && later !== undefined;
  useEffect(() => {
    if (!there) return;
    const read = () => {
      const middle = innerHeight / 2;
      const parts = [...page.current!.querySelectorAll(".chapter")].map((part) => part.getBoundingClientRect());
      let at = 0;
      parts.forEach((r, i) => {
        if (r.top <= middle) at = i + (middle - r.top) / r.height - 0.5;
      });
      world.current?.travel(at);
      setChapter(Math.min(JOIN, Math.max(0, Math.round(at))));
    };
    read();
    addEventListener("scroll", read, { passive: true });
    addEventListener("resize", read);
    return () => {
      removeEventListener("scroll", read);
      removeEventListener("resize", read);
    };
  }, [there, state, world]);

  // One's own island is built while one looks.
  useEffect(() => {
    if (chapter !== JOIN || built >= 6) return;
    const timer = setTimeout(() => setBuilt(built + 1), built === 0 ? 900 : 650);
    return () => clearTimeout(timer);
  }, [chapter, built]);

  return (
    <main className={`voyage ${state}`} ref={page}>
      <canvas ref={canvas} aria-hidden="true" />
      {!answer || !later || !option || !shown ? (
        <p className="arriving">{error ?? "Setting sail"}</p>
      ) : (
        <>
          <Places answer={answer} option={shown} chapter={chapter} days={question.delay_days} today={isApproved ? today : -1} />
          <nav className="logbook" aria-label="Parts of the introduction">
            {CHAPTERS.map((name, i) => (
              <button key={name} aria-current={i === chapter ? "step" : undefined} onClick={() => go(i)}>
                <span>{name}</span>
              </button>
            ))}
          </nav>
          <p className="reckoning" role="status" hidden={chapter < 2 || chapter === FUTURES || chapter === JOIN}>
            <span>
              If nobody acts <b className="late">{money(without(answer).expected_total)}</b>
            </span>
            {chapter >= PLANS && (
              <>
                <span>
                  With the plan <b className="plan">{money(shown.expected_total)}</b>
                  <small>
                    {money(shown.spend)} to spend, {money(less(shown.expected_total, shown.spend))} for delays
                  </small>
                </span>
                <span>
                  Saved <b>{money(less(without(answer).expected_total, shown.expected_total))}</b>
                </span>
              </>
            )}
          </p>

          <section className="chapter">
            <div>
              <h1>
                <span>A supplier is late.</span> <span>Know what to do next.</span>
              </h1>
              <p className="lead">
                This ship carries 400 bearings that your customers are waiting for. Take hold of it and pull it back:
                TRACER works out everything again while you do.
              </p>
              <Late days={question.delay_days} onChange={(delay_days) => change({ delay_days })} />
              <div className="actions">
                <button className="primary" onClick={() => go(1)}>
                  See what happens
                </button>
                <button onClick={() => go(JOIN)}>How to join</button>
              </div>
            </div>
          </section>

          <section className="chapter">
            <div>
              <h2>It begins with an email</h2>
              <p>
                TRACER is the lighthouse. It reads what suppliers write, or what your systems report, and marks the words
                it relies on. Nobody has to type anything in.
              </p>
              <Mail text={answer.email} days={question.delay_days} />
            </div>
          </section>

          <section className="chapter">
            <div>
              <h2>{waiting(answer)}</h2>
              <p>
                The email does not say who needs the bearings. Your own records do. TRACER follows the goods from the
                ship to every order, and knows what each late day costs.
              </p>
              <Choice
                label="Bearings already in stock in Hamburg"
                options={[[0, "0"], [60, "60"], [200, "200"]]}
                value={question.in_stock}
                onChange={(in_stock) => change({ in_stock })}
              />
              <Late days={question.delay_days} onChange={(delay_days) => change({ delay_days })} />
            </div>
          </section>

          <section className="chapter">
            <div>
              <h2>Three futures instead of one guess</h2>
              <p>
                Nobody knows for certain when the ship comes. So TRACER tries every plan in three: it clears early, it
                comes as the supplier says, or it takes longer. What you see at each ship is what the proposed plan would
                cost you then.
              </p>
              <p>
                In the longest one, goods from a new supplier are late as well. How likely each future is, every company
                sets for itself. A plan that only works if all goes well does not win.
              </p>
            </div>
          </section>

          <section className="chapter">
            <div>
              <h2>Every way out has a price</h2>
              <fieldset className="exits">
                <legend>Choose one, and watch the goods change their way</legend>
                {answer.options.items.map((o) => (
                  <label key={o.strategy}>
                    <input
                      type="radio"
                      name="way"
                      checked={o === option}
                      onChange={() => {
                        setChosen(o.strategy);
                        setApproved(null);
                      }}
                    />
                    <b>{strategy(o.strategy)}</b>
                    <span>{money(o.expected_total)}</span>
                    <small>{inWords(o)}</small>
                  </label>
                ))}
              </fieldset>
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
          </section>

          <section className="chapter">
            <div>
              <h2>Nothing moves until a person says yes</h2>
              <Steps option={option} approved={isApproved} />
              {acts(option).length > 0 && (
                <div className="actions">
                  <button
                    className="primary"
                    disabled={isApproved}
                    onClick={() => {
                      setToday(0);
                      setApproved(signature!);
                    }}
                  >
                    {isApproved ? "Approved" : "Approve this plan"}
                  </button>
                  {isApproved && (
                    <button onClick={() => setApproved(null)}>Turn back time</button>
                  )}
                </div>
              )}
              {isApproved ? (
                <p role="status">
                  {state === "ready" && <b className="date">{day(onDay(answer, today))}</b>} With your ERP connected, each of these would be a
                  document there now, made exactly once. Here nothing was sent anywhere.
                </p>
              ) : (
                option.decide_by && <p>This plan works if it is approved by {day(option.decide_by)}.</p>
              )}
            </div>
          </section>

          <section className="chapter">
            <div>
              <h2>Then the other supplier fails too</h2>
              {uses(option, OTHER) ? (
                <>
                  <p>
                    The lights go out at {OTHER}. TRACER sees that an approved plan has lost its source, finds the best
                    way from what is left, and brings it back to the person who decided.
                  </p>
                  <ol className="actionlist">
                    {option.actions.filter((a) => a.description.includes(OTHER)).map((a) => (
                      <li key={a.description}>
                        <s>{a.description}</s>
                      </li>
                    ))}
                    {best(later).actions.map((a) => (
                      <li key={a.description}>{a.description}</li>
                    ))}
                  </ol>
                  <p>
                    Proposed today: {money(best(later).expected_total)} expected in total, and it waits for a yes again.
                  </p>
                </>
              ) : (
                <p>
                  The lights go out at {OTHER}. The plan you chose does not need them, so it stays as it is and nobody is
                  asked again. Choose another one two steps back to see what happens when it does.
                </p>
              )}
            </div>
          </section>

          <section className="chapter">
            <div>
              <h2>Now your own harbour</h2>
              <p>
                TRACER is for distributors, wholesalers and small manufacturers who promise goods they have to wait for.
                It runs on your own server, beside the ERP you have.
              </p>
              <ol className="joining">
                <li>
                  <b>Let it read.</b> Connect your ERP, or bring three lists: stock, open purchases, customer orders.
                </li>
                <li>
                  <b>Ask it about your last ten late deliveries.</b> Compare its plans with what you did. It changes
                  nothing.
                </li>
                <li>
                  <b>Let it write, when you trust it.</b> Only what a person has approved.
                </li>
              </ol>
              <h3>What do you work with?</h3>
              <ul className="docks">
                {Object.entries(SYSTEMS).map(([key, system]) => (
                  <li key={key}>
                    <a href={`#/connect/${key}`}>{system.name}</a>
                  </li>
                ))}
              </ul>
            </div>
          </section>
        </>
      )}
    </main>
  );
}

const smoothly = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");
const DAY = 86_400_000;
const daysFrom = (answer: Answer, then: string) => (Date.parse(then) - Date.parse(answer.options.computed_at)) / DAY;
const onDay = (answer: Answer, days: number) => new Date(Date.parse(answer.options.computed_at) + days * DAY).toISOString();

/** The answer as things in the world: who waits, and what goes where. */
function picture(question: Question, answer: Answer, option: Option, chapter: number, approved: boolean, joined: number): View {
  const planned = chapter >= PLANS;
  const orders = planned ? option.likely.orders : answer.impact.orders;
  const before = answer.situation.intended!;
  const flows = planned ? option.flows : before;
  const byId = new Map(orders.map((o) => [o.id, o]));
  const names = answer.situation.names!;
  const goods = flows.flatMap(([order, , kind, source, quantity]): Goods[] => {
    const to = byId.get(order);
    if (!to) return [];
    const from = kind === "shipment" ? "ship" : kind === "offer" ? "delta" : names[source]!.includes("Bremen") ? "far" : "stock";
    const same = before.some((f) => f[0] === order && f[3] === source);
    // "Delta Bearings delivers in 4 d": the server says how long everything takes.
    const takes = to.because.map((why) => why.startsWith(names[source]!) && / in (\d+) d$/.exec(why)).find(Boolean);
    return [
      {
        from,
        to: WHO[to.customer]!,
        boxes: Number(quantity) / 10,
        tone: to.late_days > 0 && from === "ship" ? "late" : same ? "stock" : "plan",
        day: from === "ship" ? daysFrom(answer, to.complete_at!) : takes ? Number(takes[1]) : 0.5,
      },
    ];
  });
  const sooner = planned && Boolean(option.expedited?.length) ? goods.find((g) => g.from === "ship") : undefined;
  return {
    daysLate: sooner && approved ? sooner.day - 3 : question.delay_days,
    boxes: { stock: question.in_stock / 10, far: 15 },
    goods,
    customers: Object.fromEntries(
      orders.map((o) => [
        WHO[o.customer]!,
        { due: daysFrom(answer, o.due_at), complete: o.complete_at ? Math.max(0.6, daysFrom(answer, o.complete_at)) : 99 },
      ]),
    ) as View["customers"],
    futures: [Math.max(0, question.delay_days - 2), question.delay_days, question.delay_days + 5],
    otherGone: chapter >= CHANGES,
    carriedOut: approved && chapter === APPROVE,
    stands: Array.from({ length: 6 }, (_, i) => i < joined),
  };
}

/** Words that stand in the world. Everything they say is also in the text. */
function Places(props: { answer: Answer; option: Option; chapter: number; days: number; today: number }) {
  const { answer, option, chapter, today } = props;
  const planned = chapter >= PLANS;
  const orders = planned ? option.likely.orders : answer.impact.orders;
  return (
    <div className="places" aria-hidden="true">
      {chapter <= 2 && (
        <p data-at="ship" className={chapter === 0 ? "pull" : ""}>
          <b>PO-1048</b> {count(props.days, "day")} late
        </p>
      )}
      {chapter === 1 && <p data-at="lighthouse">TRACER reads</p>}
      {chapter === FUTURES &&
        option.scenarios.map((s, i) => (
          <p data-at={`future${i}`} key={s.name}>
            <b>{money(s.total)}</b> {s.name}, {s.percent} in 100
          </p>
        ))}
      {chapter >= 2 && chapter !== FUTURES && chapter < JOIN &&
        orders.map((o) => {
          const complete = o.complete_at ? daysFrom(answer, o.complete_at) : 99;
          const running = today >= 0 && chapter === APPROVE;
          const has = running && today >= complete;
          const late = running ? !has && today > daysFrom(answer, o.due_at) : o.late_days > 0;
          return (
            <p data-at={WHO[o.customer]} key={o.id} className={late ? "late" : has ? "served" : ""}>
              <b>{o.customer}</b> {has ? "has its goods" : running ? "waits" : o.late_days > 0 ? `${count(o.late_days, "day")} late` : "on time"}
            </p>
          );
        })}
      {(chapter === PLANS || chapter === CHANGES) && <p data-at="delta">{OTHER}{chapter === CHANGES && " cannot deliver"}</p>}
      {chapter === JOIN && <p data-at="own0"><b>Your company</b></p>}
    </div>
  );
}

function waiting(answer: Answer): string {
  const late = answer.impact.orders.filter((o) => o.late_days > 0).map((o) => o.customer);
  if (late.length === 0) return "Nobody has to wait";
  return `${late.join(" and ")} would wait`;
}

/** What a way means, in one sentence. */
function inWords(option: Option): string {
  const waits = option.likely.orders.filter((o) => o.late_days > 0).map((o) => o.customer);
  const who = waits.length === 0 ? "nobody waits" : `${waits.join(" and ")} ${waits.length === 1 ? "waits" : "wait"}`;
  return `${money(option.spend)} to spend now, ${who}`;
}

function Late({ days, onChange }: { days: number; onChange: (days: number) => void }) {
  return (
    <label className="late-by">
      <span>
        The delivery is <b>{count(days, "day")}</b> late
      </span>
      <input type="range" min="2" max="14" value={days} onChange={(event) => onChange(Number(event.target.value))} />
    </label>
  );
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
      <pre>
        {text.split(new RegExp(`(${said.join("|")})`)).map((part, i): ReactNode =>
          said.includes(part) ? <mark key={i}>{part}</mark> : part,
        )}
      </pre>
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
  if (option.actions.length === 0) return <p>There is nothing to do.</p>;
  return (
    <ol className="actionlist steps">
      {option.actions.map((a) => (
        <li key={a.description}>
          {a.description}
          {approved && <small>{DOCUMENTS.find(([begins]) => begins.test(a.description))?.[1]}</small>}
        </li>
      ))}
    </ol>
  );
}
