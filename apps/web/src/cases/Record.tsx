import type { Case } from "../api";
import { moment, words } from "../format";

/** Everything the system did for this case, in order. */
export function Record({ data }: { data: Case }) {
  if (data.steps.length === 0) return null;
  return (
    <details>
      <summary>Record of this case</summary>
      <table>
        <thead>
          <tr>
            <th scope="col">Step</th>
            <th scope="col">Started</th>
            <th scope="col">Took</th>
            <th scope="col">Result</th>
          </tr>
        </thead>
        <tbody>
          {data.steps.map((s, i) => (
            <tr key={i} className={s.failed ? "failed" : undefined}>
              <th scope="row">{words(s.step)}</th>
              <td>{moment(s.started_at)}</td>
              <td>{s.milliseconds} ms</td>
              <td>{s.failed ? `Failed: ${s.result}` : `Next: ${s.result}`}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.plan && (
        <p className="hint">
          Plan revision {data.plan.revision}, {data.plan.status}, fingerprint{" "}
          {data.plan.fingerprint.slice(0, 12)}. An approval counts only for exactly this plan.
        </p>
      )}
    </details>
  );
}
