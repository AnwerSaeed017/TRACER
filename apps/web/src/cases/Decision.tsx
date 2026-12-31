import { useState, type FormEvent, type ReactNode } from "react";
import { call, type Attempt, type Case, type Me, type Node, type Plan } from "../api";
import { count, money, moment, strategy, timeLeft, words } from "../format";
import { useAction } from "../useApi";
import { Affected, codeOf } from "./Affected";
import { headline } from "./needs";

type Props = { data: Case; me: Me; onChanged: (next: Case) => void };

const STEPS: Record<string, string> = {
  assess: "Finding out which orders are hit",
  investigate: "Looking for the cause",
  plan: "Calculating options",
  explain: "Writing the summary",
  decide: "Checking the decision",
  execute: "Carrying out the plan",
  learn: "Remembering how it went",
};

/** What a person has to do now: always one thing first, everything else below it. */
export function Decision({ data, me, onChanged }: Props) {
  const { busy, error, run } = useAction();
  const post = (path: string, body: unknown = {}) =>
    void run(path, () => call<Case>("POST", `/cases/${data.id}/${path}`, body).then(onChanged));
  const [affected, setAffected] = useState<Node[]>([]);
  const plan = data.plan;
  const mayPlan = me.role !== "viewer";
  const mayApprove = me.role === "approver" || me.role === "admin";
  const actions = data.analysis.proposal?.actions.length ?? 0;
  const working = !data.closure && data.needs === null;

  let content: ReactNode;
  if (data.closure) {
    content = (
      <>
        <h2>{words(data.closure.outcome)}</h2>
        <p>
          Closed by {data.closure.by}, {moment(data.closure.at)}.
        </p>
        <p>{data.closure.text}</p>
        <Actions plan={plan} data={data} />
      </>
    );
  } else if (working) {
    const next = plan?.status === "approved" ? "execute" : (data.steps.at(-1)?.result ?? "assess");
    content = (
      <>
        <h2>{STEPS[next] ?? "Working on it"}</h2>
        <p className="hint">
          {data.run_error ? `The last try failed (${data.run_error}). Trying again.` : "This page updates by itself."}
        </p>
        {plan?.status === "approved" && <Actions plan={plan} data={data} />}
      </>
    );
  } else if (data.needs === "help" || data.needs === "attention") {
    const problem = data.needs === "help" ? data.run_error : data.analysis.execution?.problem;
    content = (
      <>
        <h2>{data.needs === "help" ? "A step keeps failing" : "An action needs checking"}</h2>
        <p>{problem}</p>
        <Actions plan={plan} data={data} />
        {mayPlan && (
          <button className="primary" disabled={busy !== null} onClick={() => post("retry")}>
            Try again
          </button>
        )}
        <p className="hint">
          Trying again is safe: an action that already happened is not repeated.
          {data.needs === "attention" &&
            " If you settled the rest in the ERP yourself, close the case with “Accept the consequences”."}
        </p>
      </>
    );
  } else if (data.needs === "by_hand") {
    content = (
      <>
        <h2>Carry the plan out</h2>
        <p>The plan is approved and its goods are reserved here. No ERP is connected, so please enter this there:</p>
        <Actions plan={plan} data={data} />
        {mayPlan && (
          <button className="primary" disabled={busy !== null} onClick={() => post("done")}>
            Everything is done
          </button>
        )}
        <p className="hint">If something cannot be done, plan again under the options with new limits.</p>
      </>
    );
  } else if (data.needs === "decision" && plan) {
    content = (
      <>
        <h2>{strategy(data.analysis.proposal?.strategy ?? "")}</h2>
        <Worth data={data} plan={plan} />
        {data.decide_by && !plan.expired && (
          <p className="deadline">
            Decide by <b>{moment(data.decide_by)}</b> <span>{timeLeft(data.decide_by)}</span>
          </p>
        )}
        <Actions plan={plan} data={data} />
        {plan.approvals.map((a) => (
          <p key={a.by}>
            First approval by {a.by}, {moment(a.at)}. A second person has to approve too.
          </p>
        ))}
        {plan.expired ? (
          <p className="problem">This plan is too old to approve. Plan again with today’s data.</p>
        ) : plan.approvals_needed !== null ? (
          <button
            className="primary"
            disabled={busy !== null}
            onClick={() => post("approve", { fingerprint: plan.fingerprint })}
          >
            {data.connected ? `Approve and carry out ${count(actions, "action")}` : "Approve"}
          </button>
        ) : (
          <p className="hint">You cannot approve this plan: {plan.approval_note}.</p>
        )}
        {plan.valid_until && !plan.expired && (
          <p className="hint">
            {plan.approvals_needed === 2 && plan.approvals.length === 0
              ? "Two people have to approve this amount. "
              : ""}
            This calculation is valid until {moment(plan.valid_until)}, policy version {plan.policy_version}.
          </p>
        )}
        {mayApprove && (
          <ReasonForm label="Turn it down" ask="What should be different?" busy={busy !== null}
            onSend={(reason) => post("reject", { reason })} />
        )}
      </>
    );
  } else if (data.needs === "new_plan") {
    const execution = data.analysis.execution;
    content = (
      <>
        <h2>This case needs a new plan</h2>
        <p>
          {execution?.result === "reversed"
            ? `The plan could not be carried out and was undone: ${execution.problem}.`
            : `The last plan was turned down: ${[plan?.status_reason, ...(plan?.violations ?? [])].filter(Boolean).join("; ")}.`}
        </p>
        {execution && <Actions plan={plan} data={data} />}
        <p className="hint">Use “Plan again” under the options, with new limits if needed.</p>
      </>
    );
  } else if (data.needs === "affected") {
    const some = (data.analysis.situation?.named.length ?? 0) > 0;
    content = (
      <>
        <h2>Say what is affected</h2>
        <p>
          {some
            ? "Not everything the report names is in your lists. What was found makes no order late, but the rest might."
            : "The report names nothing that is in your lists, so nobody can say yet which orders it hits."}
        </p>
        {mayPlan ? (
          <form
            className="affected"
            onSubmit={(event) => {
              event.preventDefault();
              post("affected", { things: affected.map((n) => ({ type: n.type, key: codeOf(n) })) });
            }}
          >
            <Affected chosen={affected} onChange={setAffected} />
            <button className="primary" disabled={busy !== null || affected.length === 0}>
              {busy === "affected" ? "Working it out" : "Work out the impact"}
            </button>
          </form>
        ) : (
          <p className="hint">A planner or an approver can say it.</p>
        )}
      </>
    );
  } else {
    content = (
      <>
        <h2>No action needed</h2>
        <p>
          Nothing has to be moved, bought or announced.{" "}
          {mayApprove ? "Close the case if you agree." : "An approver can close the case."}
        </p>
        {mayApprove && (
          <ReasonForm label="Close the case" ask="Note for the record" busy={busy !== null}
            onSend={(reason) => post("accept-impact", { reason })} />
        )}
      </>
    );
  }

  return (
    <aside className="decision" aria-label="Decision">
      <p className="about">{headline(data)}</p>
      {content}
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
      {!data.closure && !working && mayPlan && (
        <div className="closing">
          <ReasonForm label="Not a disruption for us" ask="Why not?" busy={busy !== null}
            onSend={(reason) => post("dismiss", { reason })} />
          {mayApprove && data.needs !== "closing" && (
            <ReasonForm label="Accept the consequences" ask="Why is that acceptable?" busy={busy !== null}
              onSend={(reason) => post("accept-impact", { reason })} />
          )}
        </div>
      )}
    </aside>
  );
}

/** What the plan is worth next to doing nothing: the figures someone signs for. */
function Worth({ data, plan }: { data: Case; plan: Plan }) {
  const proposal = data.analysis.proposal;
  const nothing = data.analysis.options?.items.find((o) => o.strategy === "do_nothing");
  if (!proposal || !nothing || proposal.strategy === "do_nothing") return <p>{plan.rationale}</p>;
  const saves = Number(nothing.expected_total.amount) - Number(proposal.expected_total.amount);
  const rows: [string, string | number, string | number][] = [
    ["Spend now", money(nothing.spend), money(proposal.spend)],
    ...(proposal.saved && Number(proposal.saved.amount) > 0
      ? [["Not to be paid any more", "", money(proposal.saved)] as [string, string, string]]
      : []),
    ["Expected total", money(nothing.expected_total), money(proposal.expected_total)],
    ["Worst case", money(nothing.worst_total), money(proposal.worst_total)],
    ["Late orders", nothing.likely.late_orders, proposal.likely.late_orders],
  ];
  return (
    <>
      <p className="cost">
        {money({ ...nothing.expected_total, amount: String(saves) })} <span>expected saving</span>
      </p>
      <table className="worth">
        <thead>
          <tr>
            <td />
            <th scope="col">Nobody acts</th>
            <th scope="col">This plan</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, without, withPlan]) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td>{without}</td>
              <td>{withPlan}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {proposal.made_later && proposal.made_later.length > 0 && (
        <p className="problem">Later than if nobody acts: {proposal.made_later.join(", ")}.</p>
      )}
    </>
  );
}

const READABLE = 8;
const WRONG = { failed: true, outcome_unknown: true };
const DONE: Record<Attempt["status"], string> = {
  pending: "not started",
  executing: "sent, waiting for the answer",
  committed: "done",
  failed: "refused",
  compensated: "undone",
  outcome_unknown: "no answer yet",
};

/** Without the codes behind each name; they are in the tooltip, and in full where someone has to
 *  type them into an ERP. */
const short = (text: string) => text.replace(/ \([^()]*\)/g, "");

/** The plan's actions, with what became of each once it is carried out. */
function Actions({ plan, data }: { plan: Plan | null; data: Case }) {
  const actions = data.analysis.proposal?.actions ?? [];
  if (!plan || actions.length === 0) return null;
  const attempts = new Map(data.attempts.map((a) => [a.action_index, a]));
  const numbered = actions.map((action, i) => ({ action, attempt: attempts.get(i), i }));
  const list = (of: typeof numbered) => (
    <ol className="actionlist" aria-label={count(of.length, "action")}>
      {of.map(({ action, attempt, i }) => (
        <li key={i} value={i + 1} className={attempt?.status}>
          {data.needs === "by_hand" ? action.description : <span title={action.description}>{short(action.description)}</span>}
          {attempt && (
            <small>
              {DONE[attempt.status]}
              {attempt.reference && ` (${attempt.target.toUpperCase()} ${attempt.reference})`}
              {attempt.problem && `: ${attempt.problem}`}
            </small>
          )}
        </li>
      ))}
    </ol>
  );
  if (actions.length <= READABLE) return list(numbered);
  // A long plan is read by kind; what went wrong stands on its own.
  const wrong = numbered.filter(({ attempt }) => attempt && attempt.status in WRONG);
  const kinds = Map.groupBy(numbered, ({ action }) => action.kind);
  return (
    <div className="kinds">
      {wrong.length > 0 && list(wrong)}
      {[...kinds].map(([kind, of]) => {
        const done = of.filter(({ attempt }) => attempt?.status === "committed").length;
        return (
          <details key={kind}>
            <summary>
              {words(kind)}: {of.length}
              {attempts.size > 0 && `, ${done} done`}
            </summary>
            {list(of)}
          </details>
        );
      })}
    </div>
  );
}

function ReasonForm(props: {
  label: string;
  ask: string;
  busy: boolean;
  onSend: (reason: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    props.onSend(String(new FormData(event.currentTarget).get("reason")));
  };
  if (!open) return <button onClick={() => setOpen(true)}>{props.label}</button>;
  return (
    <form className="reason" onSubmit={submit}>
      <label>
        {props.ask}
        <textarea name="reason" rows={2} minLength={3} maxLength={1000} required autoFocus />
      </label>
      <button disabled={props.busy}>{props.label}</button>
      <button type="button" className="quiet" onClick={() => setOpen(false)}>
        Cancel
      </button>
    </form>
  );
}
