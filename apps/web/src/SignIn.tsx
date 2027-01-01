import { useEffect, useRef, type FormEvent } from "react";
import { call, session, type Me } from "./api";
import { SeaChart } from "./SeaChart";
import { enterDemo, isReturning, leaveForProvider, returnFromProvider, type DemoRole, type Ways } from "./identity";
import { useAction, useApi } from "./useApi";

const ROLES: [DemoRole, string, string][] = [
  ["approver", "Approver", "decides on plans"],
  ["planner", "Planner", "reports and plans, cannot approve"],
  ["admin", "Administrator", "also sets rules and imports data"],
];

export function SignIn({ onDone }: { onDone: () => void }) {
  const { busy, error, run } = useAction();
  const ways = useApi<Ways>("/sign-in");
  const returned = useRef(false);
  useEffect(() => {
    if (!isReturning() || returned.current) return;
    returned.current = true; // a code works once, also when React runs this twice
    void run("return", async () => {
      await returnFromProvider();
      onDone();
    });
  }, [run, onDone]);

  const withToken = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const token = String(new FormData(event.currentTarget).get("token")).trim();
    void run("token", async () => {
      session.start(token);
      try {
        await call<Me>("GET", "/me");
      } catch (problem) {
        sessionStorage.clear();
        throw problem;
      }
      onDone();
    });
  };
  const other = ways.data && (ways.data.demo || ways.data.providers.length > 0);
  const tokenForm = (
    <form className="token" onSubmit={withToken}>
      <label>
        Access token
        <input name="token" type="password" autoComplete="current-password" required />
      </label>
      <button className={other ? undefined : "primary"} disabled={busy !== null}>
        Sign in
      </button>
      <p className="hint">Your administrator issues tokens.</p>
    </form>
  );

  return (
    <main className="signin">
      <div className="ways">
        <p className="brand">
          <img src="/mark.svg" alt="" width="26" height="26" /> TRACER
        </p>
        <h1>See which orders a disruption will hit, and what to do about it.</h1>
        <p className="lead">
          From the first report to the change in your ERP: every number calculated, every step
          approved by a person.
        </p>
        <p>
          <a href="#/tour">See how it works on a late delivery</a>
        </p>
        {error && (
          <p className="problem" role="alert">
            {error === "authentication failed"
              ? "This token is not valid, or it has expired. Ask your administrator for a new one."
              : error}
          </p>
        )}
        {ways.error && <p className="problem">{ways.error}</p>}
        {busy === "return" && <p role="status">Signing you in.</p>}
        {ways.data?.providers.map((p) => (
          <button
            key={p.name}
            className="primary"
            disabled={busy !== null}
            onClick={() => void run(p.name, () => leaveForProvider(p.name))}
          >
            Sign in with {p.label}
          </button>
        ))}
        {ways.data?.demo && (
          <section className="demo" aria-label="Demo">
            <h2>Look around in the demo company</h2>
            {ROLES.map(([role, name, does]) => (
              <button
                key={role}
                disabled={busy !== null}
                onClick={() =>
                  void run(role, async () => {
                    await enterDemo(role);
                    onDone();
                  })
                }
              >
                <b>{name}</b> <span>{does}</span>
              </button>
            ))}
          </section>
        )}
        {ways.data &&
          (other ? (
            <details>
              <summary>Use an access token</summary>
              {tokenForm}
            </details>
          ) : (
            tokenForm
          ))}
        <p className="hint">Closing this tab signs you out.</p>
      </div>
      <SeaChart />
    </main>
  );
}
