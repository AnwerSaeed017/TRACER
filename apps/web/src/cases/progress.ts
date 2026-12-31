import type { Case } from "../api";

export type Waypoint = { name: string; state: "passed" | "here" | "ahead" };

/** Where a case is on its way. A closed case has no waypoint it is still at. */
export function waypoints(c: Pick<Case, "analysis" | "plan" | "closure" | "attempts">): Waypoint[] {
  const { impact, diagnosis, options, execution } = c.analysis;
  const carriedOut = execution?.result === "completed" || c.closure?.outcome === "recovered";
  const decided = c.plan?.status === "approved" || c.closure != null;
  const reached: [string, boolean][] = [
    ["Reported", true],
    ["Impact", impact !== undefined && !impact.unclear], // nobody knows yet what it hits
    ["Cause", diagnosis !== undefined],
    ["Options", options !== undefined],
    ["Decision", decided],
    ["Carried out", carriedOut],
  ];
  // Closed without carrying anything out: the way ends at the decision.
  const way = c.closure && !carriedOut ? reached.slice(0, 5) : reached;
  const next = c.closure ? -1 : way.findIndex(([, done]) => !done);
  return way.map(([name, done], i) => ({
    name,
    state: i === next ? "here" : done && (next < 0 || i < next) ? "passed" : "ahead",
  }));
}
