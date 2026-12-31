import type { CaseSummary, Need } from "../api";
import { words } from "../format";

export const NEEDS: Record<Need, string> = {
  decision: "Decide on the plan",
  attention: "Check an action that failed",
  new_plan: "Plan again",
  affected: "Say what is affected",
  closing: "Close the case",
  by_hand: "Carry the plan out",
  help: "Restart: a step keeps failing",
};

export const standing = (c: CaseSummary) =>
  c.needs
    ? NEEDS[c.needs]
    : c.status === "resolved" || c.status === "dismissed"
      ? words(c.status)
      : "Being worked on";

export const headline = (c: { summary: string }) => c.summary.split("\n")[0]!;

/** Something went wrong: it comes before any deadline. */
const stuck = (c: CaseSummary) => c.needs === "attention" || c.needs === "help";

/** What waits for a person first: what is stuck, then the plan that stops working soonest, then
 *  what costs most. */
export const byUrgency = (cases: CaseSummary[]) =>
  [...cases].sort(
    (a, b) =>
      Number(b.needs !== null) - Number(a.needs !== null) ||
      Number(stuck(b)) - Number(stuck(a)) ||
      (a.decide_by ?? "9").localeCompare(b.decide_by ?? "9") ||
      Number(b.if_nothing?.amount ?? 0) - Number(a.if_nothing?.amount ?? 0) ||
      b.detected_at.localeCompare(a.detected_at),
  );

/** What acting is expected to be worth: for display and sorting only. */
export const saving = (c: CaseSummary) =>
  c.if_nothing && c.with_plan ? Number(c.if_nothing.amount) - Number(c.with_plan.amount) : 0;
