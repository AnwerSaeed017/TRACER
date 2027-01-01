import { useEffect, useRef, useState, type ReactNode } from "react";
import type { CasePage, Policy, Table } from "../api";
import type { PageProps } from "../App";
import { Access } from "../data/Access";
import { stillNeeded } from "../data/mapping";
import { moment } from "../format";
import { useApi } from "../useApi";
import { SYSTEMS, type System } from "./systems";
import { useWorld } from "./useWorld";

/** What stands on one's own island when a step is done. */
const STANDS = ["Your rules", "The way in", "Your goods and orders", "TRACER watches", "News by itself", "The way back"];
const QUIET = { daysLate: 7, boxes: { stock: 6, far: 15 }, goods: [], futures: [], otherGone: false, carriedOut: false };

/** From nothing to the first answer about the company's own orders. What is done is known from the
 *  data itself: nobody ticks anything off. */
export function ConnectPage({ id, me }: PageProps) {
  const chosen = SYSTEMS[id ?? ""];
  const policy = useApi<Policy>("/policy");
  const tables = useApi<Table[]>("/tables", 10); // what a connector sends appears by itself
  const open = useApi<CasePage>("/cases?show=open&limit=1", 10);
  const closed = useApi<CasePage>("/cases?show=closed&limit=1");
  const known = tables.data ?? [];
  const needed = stillNeeded(known);
  const arrived = known.filter((t) => t.known > 0);
  const asked = (open.data?.items.length ?? 0) + (closed.data?.items.length ?? 0) > 0;
  const error = policy.error ?? tables.error;
  const done = [Boolean(policy.data && policy.data.version > 0), arrived.length > 0, known.length > 0 && needed.length === 0, asked];

  // The step somebody is reading shows what it will bring.
  const [reading, setReading] = useState(0);
  const page = useRef<HTMLElement>(null);
  const shore = useRef<HTMLElement>(null);
  useEffect(() => {
    const seen = new IntersectionObserver(
      (steps) => steps.forEach((s) => s.isIntersecting && setReading([...s.target.parentElement!.children].indexOf(s.target))),
      { rootMargin: "-35% 0px -60%" },
    );
    page.current?.querySelectorAll(".course > li").forEach((step) => seen.observe(step));
    return () => seen.disconnect();
  }, [chosen]);
  const { canvas, state } = useWorld({ ...QUIET, stands: STANDS.map((_, i) => done[i] || (chosen !== undefined && i === reading)) }, shore, {}, false);

  return (
    <main className={`anchorage ${state}`} ref={page}>
      <aside ref={shore} aria-hidden="true">
        <canvas ref={canvas} />
        <div className="places">
          {STANDS.map((name, i) => (done[i] || (chosen && i === reading)) && (
            <p key={name} data-at={`own${i}`} className={done[i] ? "served" : ""}>
              <b>{name}</b> {!done[i] && "with this step"}
            </p>
          ))}
        </div>
      </aside>
      <div className="sheet">
        <h1>{chosen ? `Connect ${chosen.program ? chosen.name : "your system"}` : "Where are your orders and stock?"}</h1>
        <p className="lead">
          {chosen ? chosen.way : "Choose the system that knows them. You can combine several, for example stock from a warehouse list and orders from Odoo"}.
        </p>
        {error && <p className="problem">{error}</p>}
        <ul className="systems" aria-label="Systems">
          {Object.entries(SYSTEMS).map(([key, system]) => (
            <li key={key}>
              <a href={`#/connect/${key}`} aria-current={key === id ? "true" : undefined}>
                <b>{system.name}</b>
                {!chosen && <span>{system.way}</span>}
              </a>
            </li>
          ))}
        </ul>
        {chosen && me.role !== "admin" && (
          <p className="note">An administrator of {me.tenant} has to do the first three steps. You can read along.</p>
        )}
        {chosen && (
          <ol className="course short">
            <Stage title="Say how your company counts" done={done[0]}>
              <p>
                In which currency, in which time zone, and who may approve how much. Without it, “due on the 5th” could be
                the wrong day.
              </p>
              <a href="#/rules">Open the rules</a>
            </Stage>
            <Stage title="Let TRACER read" done={done[1]}>
              <Reading id={id!} system={chosen} admin={me.role === "admin"} />
            </Stage>
            <Stage title="Look at what arrived" done={done[2]}>
              {arrived.length === 0 ? (
                <p>Nothing yet. This page looks again every 10 seconds.</p>
              ) : (
                <table>
                  <tbody>
                    {arrived.map((t) => (
                      <tr key={t.key}>
                        <th scope="row">{t.label}</th>
                        <td>{t.known.toLocaleString("en-GB")}</td>
                        <td className="hint">{t.as_of && `as of ${moment(t.as_of)}`}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {needed.length > 0 && (
                <p>
                  For the first answer, still needed: {needed.map((t) => t.label.toLowerCase()).join(", ")}. The page{" "}
                  <a href="#/data">Data</a> says what every other list makes possible.
                </p>
              )}
              {arrived.length > 0 && (
                <p>
                  Compare {arrived.length === 1 ? "this number" : "these numbers"} with your system, and{" "}
                  <a href="#/network">look up</a> an order that you know well. If it is right, the rest usually is.
                </p>
              )}
            </Stage>
            <Stage title="Ask about a real case from last month" done={done[3]}>
              <p>
                Report a delay whose end you know, and compare the answer with what was done then. That says more about
                TRACER than any demonstration.
              </p>
              {needed.length === 0 && me.role !== "viewer" && <a href="#/cases/report">Report a disruption</a>}
            </Stage>
            <Stage title="Let the news come by itself">
              <p>
                Forward the mailbox your suppliers write to. Whoever runs TRACER sets up the address, described in
                INTEGRATION.md, section 3. Emails in which nothing is recognised are shown to you and never thrown away.
              </p>
            </Stage>
            <Stage title="Later: let TRACER write">
              <p>
                Until now an approved plan is a list of what to enter by hand, so nothing can go wrong in your system. When
                you trust the plans, whoever runs TRACER {chosen.program ? "enters the address of the connector" : "gives it the address of your service"} in
                the setting CONNECTORS. Try it with a copy of your system first.
              </p>
              <p>
                Reservations, transfers and allocations can be undone. Purchases, cancellations and messages to customers
                cannot, so they always come last.
              </p>
            </Stage>
          </ol>
        )}
      </div>
    </main>
  );
}

/** ``done`` undefined: TRACER cannot see whether this was done. */
function Stage({ title, done, children }: { title: string; done?: boolean; children: ReactNode }) {
  return (
    <li className={done ? "done" : undefined}>
      <h2>
        {title}
        {done && <em className="need">done</em>}
      </h2>
      {children}
    </li>
  );
}

function Reading({ id, system, admin }: { id: string; system: System; admin: boolean }) {
  const { program } = system;
  if (id === "lists")
    return (
      <>
        <p>
          Export stock, open purchases and open customer orders as Excel or CSV, in your language and with your column
          names. TRACER proposes what each column is, you confirm it once, and the next file is read the same way.
        </p>
        <a href="#/data">Bring the first list</a>
        <p className="hint">Afterwards, a scheduled job can send the same lists every night. That page shows how.</p>
      </>
    );
  return (
    <>
      <p>
        {program
          ? program.user
          : "Send the current state to POST /api/v1/master-data as often as you like: what did not change is left alone. INTEGRATION.md, section 2, has a complete example."}
      </p>
      <p>Then give the {program ? "connector" : "program"} a token. It may bring data in and nothing else.</p>
      {admin ? <Access name={program?.name ?? "Middleware"} /> : <p className="hint">Only an administrator can create one.</p>}
      {program && (
        <details className="for-it">
          <summary>For your IT: settings and start</summary>
          <p>Write the settings into a file on your server, and start the connector from the image of TRACER:</p>
          <pre className="command">
            {`# ${id}.env\n${program.environment}\nTRACER_URL=${location.origin}\nTRACER_TOKEN=<the token from above>\nCONNECTOR_TOKEN=<a password you make up, 16 characters or more>\n\ndocker run --detach --env-file ${id}.env --publish 127.0.0.1:8200:8200 tracer \\\n  uvicorn --factory ${program.factory} --host 0.0.0.0 --port 8200`}
          </pre>
          <p className="hint">
            What few systems have a field for, such as what it costs to call off a purchase, are more settings of the
            connector: INTEGRATION.md, section 4. Left out, TRACER does not propose that way out and says so.
          </p>
        </details>
      )}
    </>
  );
}
