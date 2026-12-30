import { useState } from "react";
import { call, type Ontology, type Operations } from "./api";
import type { PageProps } from "./App";
import { count, words } from "./format";
import { useAction, useApi } from "./useApi";

type Report = { created: number; updated: number; unchanged: number; rejected: number; problems: string[] };

export function SystemPage({ me }: PageProps) {
  const { data, error } = useApi<Operations>("/operations", 5);
  const ontology = useApi<Ontology>("/ontology");
  if (!data) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;
  const waiting = (data.outbox.pending ?? 0) + (data.outbox.processing ?? 0);
  const dead = data.outbox.dead ?? 0;
  const failed = data.runs.failed ?? 0;
  return (
    <main className="sheet page">
      <h1>
        {dead + failed === 0 ? "Everything is running" : `${count(dead + failed, "item")} need help`}
      </h1>
      <ul className="plain">
        <li>{waiting === 0 ? "No event is waiting." : `${count(waiting, "event")} on the way.`}</li>
        {dead > 0 && (
          <li className="problem">
            {count(dead, "event")} could not be delivered. An operator can repeat them with “tracer
            outbox replay”.
          </li>
        )}
        <li>
          Cases:{" "}
          {Object.entries(data.runs)
            .map(([status, n]) => `${n} ${status}`)
            .join(", ") || "none yet"}
          .
        </li>
        <li>
          Signals in documents are read by {data.reads_signals === "model" ? "a language model, with keywords as fallback" : "keywords; no language model is configured"}.
        </li>
      </ul>
      <section>
        <h2>Language model use, last 7 days</h2>
        {data.models.length === 0 ? (
          <p>No calls.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">Task</th>
                <th scope="col">Model</th>
                <th scope="col">Outcome</th>
                <th scope="col">Calls</th>
                <th scope="col">Tokens</th>
                <th scope="col">Average time</th>
              </tr>
            </thead>
            <tbody>
              {data.models.map((m) => (
                <tr key={m.task + m.model + m.outcome}>
                  <th scope="row">{words(m.task)}</th>
                  <td>{m.model}</td>
                  <td>{m.outcome}</td>
                  <td>{m.calls}</td>
                  <td>{m.tokens.toLocaleString("en-GB")}</td>
                  <td>{(m.average_milliseconds / 1000).toFixed(1)} s</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      {me.role === "admin" && <Import />}
      {ontology.data && (
        <section>
          <h2>What can be described</h2>
          <p className="hint">Vocabulary: {ontology.data.packages.join(", ")}</p>
          <details>
            <summary>
              {count(ontology.data.entity_types.length, "kind")} of things,{" "}
              {count(ontology.data.relation_types.length, "kind")} of connections
            </summary>
            <p>{ontology.data.entity_types.map((t) => t.name).join(", ")}</p>
            <p>{ontology.data.relation_types.map((t) => t.name).join(", ")}</p>
          </details>
        </section>
      )}
    </main>
  );
}

function Import() {
  const { busy, error, run } = useAction();
  const [report, setReport] = useState<Report | null>(null);
  return (
    <section>
      <h2>Import master data</h2>
      <p>
        A JSON file from your ERP or WMS. Importing the same file again changes nothing; the file is
        kept as the source of every fact in it.
      </p>
      <input
        type="file"
        accept="application/json,.json"
        aria-label="Master data file"
        disabled={busy !== null}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (!file) return;
          setReport(null);
          void run("import", async () =>
            setReport(await call<Report>("POST", "/master-data", await file.text())),
          );
        }}
      />
      {busy && <p>Importing.</p>}
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
      {report && (
        <>
          <p role="status">
            {report.created} created, {report.updated} updated, {report.unchanged} unchanged,{" "}
            {report.rejected} rejected.
          </p>
          <ul className="plain">
            {report.problems.slice(0, 20).map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
