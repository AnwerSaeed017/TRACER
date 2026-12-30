import type { Case } from "../api";
import { waypoints } from "./progress";

/** The case's way from report to result, as a course with waypoints. */
export function Track({ data }: { data: Case }) {
  const working = !data.closure && data.needs === null;
  return (
    <ol className={`track-line ${working ? "working" : ""}`} aria-label="Progress">
      {waypoints(data).map((w) => (
        <li key={w.name} className={w.state} aria-current={w.state === "here" ? "step" : undefined}>
          {w.name}
        </li>
      ))}
    </ol>
  );
}
