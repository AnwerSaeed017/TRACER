import { useState, type DragEvent } from "react";
import { call, type Connection, type ImportReport, type LinesRead, type Look, type Policy, type Table } from "../api";
import type { PageProps } from "../App";
import { count, day, moment } from "../format";
import { useAction, useApi } from "../useApi";
import { FileCheck } from "./FileCheck";
import { couldHave, sourceOf, stillNeeded } from "./mapping";

type Imported = { read: LinesRead; report: ImportReport };

/** What is known, what is missing, and one place to bring a file to. */
export function DataPage({ me }: PageProps) {
  const { data: tables, error, reload } = useApi<Table[]>("/tables");
  const policy = useApi<Policy>("/policy");
  const [looked, setLooked] = useState<{ look: Look; name: string; source: string } | null>(null);
  const [done, setDone] = useState<{ table: Table; result: Imported; source: string } | null>(null);
  const [over, setOver] = useState(false);
  const { busy, error: refused, run } = useAction();
  if (!tables) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;

  const admin = me.role === "admin";
  const needed = stillNeeded(tables);
  const source = sourceOf(tables);

  const bring = (file: File | undefined, table?: string) => {
    if (!file) return;
    setDone(null);
    void run(table ?? "file", async () => {
      const query = new URLSearchParams({ source, ...(table && { table }) });
      const look = await call<Look>("POST", `/tables/files?${query}`, file);
      setLooked({ look, name: file.name, source });
    });
  };
  const drop = (event: DragEvent) => {
    event.preventDefault();
    setOver(false);
    if (admin && !looked) bring(event.dataTransfer.files[0]);
  };

  if (looked)
    return (
      <FileCheck
        {...looked}
        tables={tables}
        onLeave={() => setLooked(null)}
        onImported={(table, result, from) => {
          setLooked(null);
          setDone({ table, result, source: from });
          void reload();
        }}
      />
    );

  return (
    <main
      className="sheet page"
      onDragOver={(event) => {
        event.preventDefault();
        setOver(admin);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={drop}
    >
      <h1>
        {needed.length === 0
          ? "The tables that matter most are here"
          : `Still needed: ${needed.map((t) => t.label.toLowerCase()).join(", ")}`}
      </h1>
      <p className="lead">
        Export these lists from your business system as Excel or CSV, in your own language and with your
        own column names. Each one makes more possible, in any order.
      </p>

      {admin && policy.data?.version === 0 && (
        <p className="note">
          First say in which currency and time zone your company works: amounts count in{" "}
          {policy.data.settings.currency} and days in {policy.data.settings.time_zone} until then.{" "}
          <a href="#/rules">Set currency and time zone</a>
        </p>
      )}
      {done && <Done {...done} />}
      {refused && (
        <p className="problem" role="alert">
          {refused}
        </p>
      )}
      {admin ? (
        <label className={over ? "drop over" : "drop"}>
          <strong>{busy ? "Reading the file" : "Bring a file"}</strong>
          <span>
            {busy ? "This takes a few seconds for a long list." : "Drop it here or choose it. Nothing is imported before you have seen how it is read."}
          </span>
          <input
            type="file"
            accept=".csv,.txt,.tsv,.xlsx,.xls,.xlsb,.ods"
            disabled={busy !== null}
            onChange={(event) => {
              bring(event.target.files?.[0]);
              event.target.value = "";
            }}
          />
        </label>
      ) : (
        <p className="hint">An administrator can bring files.</p>
      )}

      <table className="tables">
        <thead>
          <tr>
            <th scope="col">Table</th>
            <th scope="col">Known</th>
            <th scope="col">What it is good for</th>
          </tr>
        </thead>
        <tbody>
          {[...tables].sort((a, b) => Number(b.needed) - Number(a.needed)).map((t) => (
            <Row key={t.key} table={t} />
          ))}
        </tbody>
      </table>
      {admin && <Programs tables={tables} source={source} />}
    </main>
  );
}

function Row({ table }: { table: Table }) {
  const more = couldHave(table);
  return (
    <tr>
      <th scope="row">
        <strong>{table.label}</strong>
        {table.needed && table.known === 0 && <em className="need">needed</em>}
      </th>
      <td>
        {table.known === 0 ? "nothing yet" : table.known.toLocaleString("en-GB")}
        {table.as_of && <span className="hint"> as of {moment(table.as_of)}</span>}
      </td>
      <td>
        {table.gives}
        {more.length > 0 && (
          <details>
            <summary>{count(more.length, "detail")} would tell more</summary>
            <ul className="plain">
              {more.map((f) => (
                <li key={f.name}>
                  {f.label}, known for {f.known} of {table.known}: {f.gives}
                </li>
              ))}
            </ul>
          </details>
        )}
      </td>
    </tr>
  );
}

function Done({ table, result, source }: { table: Table; result: Imported; source: string }) {
  const { read, report } = result;
  const changed = [
    report.created && `${report.created} new`,
    report.updated && `${report.updated} changed`,
    report.ended && `${report.ended} over`,
  ].filter(Boolean);
  return (
    <section className="note" role="status">
      <h2>
        {table.label}: {read.used} of {count(read.lines, "line")} imported
      </h2>
      <p>
        {changed.length ? `${changed.join(", ")}. ` : "Nothing was different from what is known. "}
        The next file with these columns, from {source}, is read the same way.
      </p>
      {[...read.problems.filter((p) => p.left_out).map((p) => `Line ${p.line}: ${p.text}`), ...report.problems]
        .slice(0, 10)
        .map((p) => (
          <p key={p} className="hint">
            {p}
          </p>
        ))}
    </section>
  );
}

/** A nightly job sends the files; it can do nothing else. */
function Programs({ tables, source }: { tables: Table[]; source: string }) {
  const { data, reload } = useApi<Connection[]>("/connections");
  const { busy, error, run } = useAction();
  const [token, setToken] = useState<string | null>(null);
  const known = tables.filter((t) => t.mappings.length);
  if (known.length === 0) return null; // the first files are brought by hand
  const example = known.find((t) => t.as_of) ?? known[0]!;
  return (
    <section>
      <h2>Let your system send them every night</h2>
      <p>
        Stock and orders change daily. A scheduled job can send the same exports; it may bring data in
        and nothing else. A file that suddenly lacks most of what is known is refused.
      </p>
      <pre className="command">
        {`curl -X PUT -H "Authorization: Bearer $TRACER_TOKEN" --data-binary @${example.key}.csv \\\n  ${location.origin}/api/v1/tables/${example.mappings[0]?.source_system ?? source}/${example.key}`}
      </pre>
      {data && data.length > 0 && (
        <ul className="plain">
          {data.map((c) => (
            <li key={c.id}>
              {c.name}, valid until {day(c.expires_at)} {new Date(c.expires_at).getFullYear()}{" "}
              <button
                className="link"
                disabled={busy !== null}
                onClick={() =>
                  void run("end", async () => {
                    await call("DELETE", `/connections/${c.id}`);
                    setToken(null); // it may be the one that has just ended
                    await reload();
                  })
                }
              >
                End access
              </button>
            </li>
          ))}
        </ul>
      )}
      {token ? (
        <p className="note" role="status">
          Copy this token into the job now. It is not shown again: <code>{token}</code>
        </p>
      ) : (
        <form
          className="inline"
          onSubmit={(event) => {
            event.preventDefault();
            const name = String(new FormData(event.currentTarget).get("name"));
            void run("connect", async () => {
              setToken((await call<{ token: string }>("POST", "/connections", { name })).token);
              await reload();
            });
          }}
        >
          <label>
            Name of the job
            <input name="name" required maxLength={100} placeholder="Nightly ERP export" />
          </label>
          <button disabled={busy !== null}>Create a token</button>
        </form>
      )}
      {error && <p className="problem">{error}</p>}
    </section>
  );
}
