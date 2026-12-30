import { useState, type FormEvent, type ReactNode } from "react";
import { call, type Attempt, type Case, type Me, type Plan } from "../api";
import { count, money, moment, strategy, words } from "../format";
import { useAction } from "../useApi";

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
  const plan = data.plan;
  const mayPlan = me.role !== "viewer";
  const mayApprove = me.role === "approver" || me.role === "admin";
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
        <p className="cost">
          {money(plan.cost)} <span>to spend now</span>
        </p>
        <p>{plan.rationale}</p>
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
            {data.connected ? "Approve and carry out" : "Approve"}
          </button>
        ) : (
          <p className="hint">You cannot approve this plan: {plan.approval_note}.</p>
        )}
        {plan.valid_until && !plan.expired && (
          <p className="hint">
            {plan.approvals_needed === 2 && plan.approvals.length === 0
              ? "Two people have to approve this amount. "
              : ""}
            Valid until {moment(plan.valid_until)}, policy version {plan.policy_version}.
          </p>
        )}
        <Actions plan={plan} data={data} />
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
  } else {
    content = (
      <>
        <h2>No action needed</h2>
        <p>Nothing has to be moved, bought or announced. Close the case if you agree.</p>
        {mayApprove && (
          <ReasonForm label="Close the case" ask="Note for the record" busy={busy !== null}
            onSend={(reason) => post("accept-impact", { reason })} />
        )}
      </>
    );
  }

  return (
    <aside className="decision" aria-label="Decision">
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

const DONE: Record<Attempt["status"], string> = {
  pending: "not started",
  executing: "sent, waiting for the answer",
  committed: "done",
  failed: "refused",
  compensated: "undone",
  outcome_unknown: "no answer yet",
};

/** The plan's actions, with what became of each once it is carried out. */
function Actions({ plan, data }: { plan: Plan | null; data: Case }) {
  const actions = data.analysis.proposal?.actions ?? [];
  if (!plan || actions.length === 0) return null;
  const attempts = new Map(data.attempts.map((a) => [a.action_index, a]));
  return (
    <ol className="actionlist" aria-label={count(actions.length, "action")}>
      {actions.map((action, i) => {
        const attempt = attempts.get(i);
        return (
          <li key={i} className={attempt?.status}>
            {action.description}
            {attempt && (
              <small>
                {DONE[attempt.status]}
                {attempt.reference && ` (${attempt.target.toUpperCase()} ${attempt.reference})`}
                {attempt.problem && `: ${attempt.problem}`}
              </small>
            )}
          </li>
        );
      })}
    </ol>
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
