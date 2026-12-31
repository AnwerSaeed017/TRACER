import { useEffect, useState } from "react";
import { call, type Field, type ImportReport, type LinesRead, type Look, type Mapping, type Preview, type Table } from "../api";
import { count, day, plural, words } from "../format";
import { useAction } from "../useApi";
import { assign, fix, missing } from "./mapping";

type Props = {
  look: Look;
  name: string;
  source: string;
  tables: Table[];
  onLeave: () => void;
  onImported: (table: Table, result: { read: LinesRead; report: ImportReport }, source: string) => void;
};

/** How a file is read: proposed, corrected by a person, and shown with its result before anything
 *  is imported. */
export function FileCheck(props: Props) {
  const [look, setLook] = useState(props.look);
  const [mapping, setMapping] = useState(props.look.mapping);
  const [source, setSource] = useState(props.source);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const { busy, error, run } = useAction();
  const table = props.tables.find((t) => t.key === look.table)!;
  const lacking = missing(table, mapping);
  const body = { source_system: source, table: table.key, mapping };
  const asked = JSON.stringify(body);
  const ready = lacking.length === 0 && /^[a-z0-9][a-z0-9_.-]{1,59}$/.test(source);

  // The result follows every change, a moment after the last one.
  useEffect(() => {
    if (!ready) return setPreview(null);
    let current = true;
    const timer = setTimeout(async () => {
      try {
        const found = await call<Preview>("POST", `/tables/files/${look.file_id}/preview`, asked);
        if (!current) return;
        setPreview(found);
        setRefused(null);
      } catch (problem) {
        if (!current) return;
        setPreview(null);
        setRefused((problem as Error).message);
      }
    }, 300);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [asked, ready, look.file_id]);

  const other = (key: string) =>
    void run("table", async () => {
      const file = await call<Look>("POST", `/tables/files/${look.file_id}/look`, { source_system: source, table: key });
      setLook(file);
      setMapping(file.mapping);
    });
  const change = (part: Partial<Mapping>) => setMapping({ ...mapping, ...part });
  const numbers = table.fields.some((f) => mapping.columns[f.name] && ["quantity", "money", "days"].includes(f.reads));
  const dates = table.fields.some((f) => mapping.columns[f.name] && f.reads === "date");
  const absent = table.fields.filter((f) => !mapping.columns[f.name]);

  return (
    <main className="sheet page">
      <button className="link" onClick={props.onLeave}>
        Back without importing
      </button>
      <h1>
        {props.name}: {count(look.lines, "line")}
      </h1>
      <div className="inline">
        <label>
          This is
          <select value={table.key} disabled={busy !== null} onChange={(event) => other(event.target.value)}>
            {props.tables.map((t) => (
              <option key={t.key} value={t.key}>
                {t.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          from the system called
          <input value={source} onChange={(event) => setSource(event.target.value.toLowerCase())} maxLength={60} />
        </label>
      </div>
      {look.questions.map((q) => (
        <p key={q} className="problem">
          {q}
        </p>
      ))}

      <section>
        <h2>Which column is what</h2>
        <table>
          <thead>
            <tr>
              <th scope="col">Your column</th>
              <th scope="col">Examples</th>
              <th scope="col">Is</th>
            </tr>
          </thead>
          <tbody>
            {look.columns.map((c) => {
              const field = Object.keys(mapping.columns).find((f) => mapping.columns[f] === c.name) ?? "";
              return (
                <tr key={c.name} className={field ? undefined : "unused"}>
                  <th scope="row">{c.name}</th>
                  <td className="hint">{c.examples.join(" | ") || "empty"}</td>
                  <td>
                    <select
                      aria-label={`${c.name} is`}
                      value={field}
                      onChange={(event) => setMapping(assign(mapping, c.name, event.target.value))}
                    >
                      <option value="">not used</option>
                      {table.fields.map((f) => (
                        <option key={f.name} value={f.name}>
                          {f.label}
                          {f.required ? " (needed)" : ""}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="inline">
          {numbers && (
            <label>
              Numbers are written
              <select value={mapping.decimal ?? ""} onChange={(e) => change({ decimal: (e.target.value || null) as Mapping["decimal"] })}>
                <option value="">either way, it makes no difference here</option>
                <option value=".">1,250.50</option>
                <option value=",">1.250,50</option>
              </select>
            </label>
          )}
          {dates && (
            <label>
              Dates are written
              <select value={mapping.dates ?? ""} onChange={(e) => change({ dates: (e.target.value || null) as Mapping["dates"] })}>
                <option value="">either way, it makes no difference here</option>
                <option value="DMY">day, month, year</option>
                <option value="MDY">month, day, year</option>
                <option value="YMD">year, month, day</option>
              </select>
            </label>
          )}
        </div>
      </section>

      {absent.length > 0 && (
        <details open={lacking.length > 0}>
          <summary>
            {lacking.length > 0
              ? `Needed and not in this file: ${lacking.map((f) => f.label.toLowerCase()).join(", ")}`
              : `${count(absent.length, "detail")} this file does not have`}
          </summary>
          <p className="hint">If it is the same for every line, write it here. Otherwise leave it empty.</p>
          <div className="rules">
            {absent.map((f) => (
              <Fixed key={f.name} field={f} value={mapping.constants[f.name] ?? ""} onChange={(v) => setMapping(fix(mapping, f.name, v))} />
            ))}
          </div>
        </details>
      )}

      <div>
        <label className="check">
          <input type="checkbox" checked={mapping.complete} onChange={(e) => change({ complete: e.target.checked })} />
          This is the whole list: what is known and not in it any more is over
        </label>
        <label className="check">
          <input type="checkbox" checked={mapping.repeats} onChange={(e) => change({ repeats: e.target.checked })} />
          An empty cell of an order means the same as on the line above
        </label>
      </div>

      {refused && <p className="problem">{refused}</p>}
      {preview && <Result preview={preview} table={table} mapping={mapping} onExplain={change} />}
      {error && (
        <p className="problem" role="alert">
          {error}
        </p>
      )}
      <div className="inline">
        <button
          className="primary"
          disabled={busy !== null || !preview || preview.read.used === 0}
          onClick={() =>
            void run("import", async () =>
              props.onImported(table, await call("POST", `/tables/files/${look.file_id}/import`, asked), source),
            )
          }
        >
          {busy === "import" ? "Importing" : preview ? `Import ${count(preview.read.used, "line")}` : "Import"}
        </button>
      </div>
    </main>
  );
}

function Fixed({ field, value: current, onChange }: { field: Field; value: string; onChange: (v: string) => void }) {
  return (
    <label>
      {field.label}
      {field.choices ? (
        <select value={current} onChange={(event) => onChange(event.target.value)}>
          <option value="">not known</option>
          {Object.entries(field.choices).map(([key, text]) => (
            <option key={key} value={key}>
              {text}
            </option>
          ))}
        </select>
      ) : (
        <input defaultValue={current} onBlur={(event) => onChange(event.target.value)} />
      )}
      {field.gives && <span className="hint">{field.gives}</span>}
    </label>
  );
}

/** What the lines say in TRACER's words, what cannot be read, and what would change. */
function Result({ preview, table, mapping, onExplain }: { preview: Preview; table: Table; mapping: Mapping; onExplain: (part: Partial<Mapping>) => void }) {
  const { read } = preview;
  const shown = table.fields.filter((f) => read.sample.some((line) => line[f.name] !== undefined));
  const left = read.problems.filter((p) => p.left_out);
  const unnamed = Object.entries(preview.unnamed);
  // Words that were explained stay on screen, so that a wrong answer can be changed.
  const explain = (["unit", "status"] as const).flatMap((reads) => {
    const key: "units" | "statuses" = reads === "unit" ? "units" : "statuses";
    const field = table.fields.find((f) => f.reads === reads);
    const list = [...new Set([...Object.keys(mapping[key]), ...(read.unknown_words[reads] ?? [])])];
    return field ? list.map((word) => ({ word, key, field })) : [];
  });
  return (
    <section>
      <h2>
        {read.used === read.lines
          ? `All ${count(read.lines, "line")} can be used`
          : `${read.used} of ${count(read.lines, "line")} can be used`}
      </h2>
      {explain.length > 0 && (
        <div className="inline">
          {explain.map(({ word, key, field }) => (
            <label key={key + word}>
              “{word}” means
              <select
                value={mapping[key][word] ?? ""}
                onChange={(event) => {
                  const { [word]: _, ...others } = mapping[key];
                  onExplain({ [key]: event.target.value ? { ...others, [word]: event.target.value } : others });
                }}
              >
                <option value="">leave these lines out</option>
                {Object.entries(field.choices ?? {}).map(([k, text]) => (
                  <option key={k} value={k}>
                    {text}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      )}
      {read.sample.length > 0 && (
        <table>
          <caption className="hint">The first lines, as they are understood</caption>
          <thead>
            <tr>
              {shown.map((f) => (
                <th key={f.name} scope="col">
                  {f.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {read.sample.map((line, i) => (
              <tr key={i}>
                {shown.map((f) => (
                  <td key={f.name}>{shownAs(f, line[f.name])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <ul className="plain">
        {Object.keys(preview.new).length > 0 && (
          <li>New: {Object.entries(preview.new).map(([kind, n]) => count(n, thing(kind), plural(thing(kind)))).join(", ")}.</li>
        )}
        {preview.ends > 0 && (
          <li className={preview.ends > 20 && preview.ends * 2 > preview.of ? "problem" : undefined}>
            {preview.ends} of {preview.of} known entries are not in this file and would be over.
          </li>
        )}
        {unnamed.length > 0 && (
          <li>
            Only a code so far, until a list with names comes:{" "}
            {unnamed
              .map(([kind, codes]) => `${thing(kind)} ${codes.slice(0, 5).join(", ")}${codes.length > 5 ? " and more" : ""}`)
              .join("; ")}
            .
          </li>
        )}
        {left.slice(0, 8).map((p) => (
          <li key={`${p.line}${p.text}`} className="hint">
            Line {p.line} is left out. {p.text}
          </li>
        ))}
        {read.problem_count > Math.min(left.length, 8) && (
          <li className="hint">{count(read.problem_count, "remark")} in all; a cell that is not needed is only skipped.</li>
        )}
      </ul>
    </section>
  );
}

const thing = (kind: string) => words(kind).toLowerCase();
const shownAs = (field: Field, cell: string | undefined) =>
  cell === undefined ? "" : (field.choices?.[cell] ?? (field.reads === "date" ? day(cell) : cell));
