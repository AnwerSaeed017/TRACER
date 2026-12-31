import { describe, expect, it } from "vitest";
import type { Analysis, Case, CaseSummary, Flow, OrderOutcome } from "../api";
import { timeLeft } from "../format";
import { byUrgency } from "./needs";
import { supplyPath } from "./path";
import { waypoints } from "./progress";

const none = { amount: "0", currency: "USD" };
const order = (id: string, late_days: number): OrderOutcome => ({
  id, label: id, customer: "", due_at: "2026-11-11T09:00:00Z", late_days, because: [],
  without_disruption: 0, complete_at: "2026-11-16T09:00:00Z", penalty: none,
}); // prettier-ignore
const outcome = (...orders: OrderOutcome[]) => ({ late_orders: 1, penalty: none, expected_total: none, orders });
const option = (strategy: string, flows: Flow[], ...orders: OrderOutcome[]) => ({
  strategy, flows, recommended: true, spend: none, expected_total: none, worst_total: none,
  proven_optimal: true, likely: outcome(...orders), scenarios: [], actions: [],
}); // prettier-ignore

// "ship" is late. It was to serve A and B; C has its own stock.
const intended: Flow[] = [
  ["A", "pump", "shipment", "ship", "5"],
  ["B", "pump", "shipment", "ship", "3"],
  ["C", "pump", "lot", "own", "1"],
];
const nothing = option("do_nothing", intended, order("A", 5), order("B", 0), order("C", 0));
const bought: Flow[] = [["A", "pump", "offer", "other", "5"], ...intended.slice(1)];
const plan = option("balanced", bought, order("A", 0), order("B", 0), order("C", 0));
const analysis = {
  situation: { intended, hit: ["ship"], names: { ship: "SHIP", own: "LOT", other: "Supplier", pump: "pump" } },
  impact: outcome(order("A", 5), order("B", 0), order("C", 0)),
  options: { items: [nothing, plan] },
} as unknown as Analysis;

describe("the way goods take", () => {
  it("shows what is late if nobody acts, and leaves out who is not concerned", () => {
    const path = supplyPath(analysis, null)!;
    expect(path.links).toEqual([{ source: "ship", order: "A", state: "late", goods: "5 x pump" }]);
    expect(path.sources).toEqual([{ id: "ship", label: "SHIP", hit: true, parts: [], instead: [] }]);
  });

  it("shows what the plan replaces, and with what", () => {
    const states = Object.fromEntries(supplyPath(analysis, plan)!.links.map((l) => [l.source, l.state]));
    expect(states).toEqual({ ship: "lost", other: "new" });
  });

  it("follows a late component to what is made from it, and shows what the plan makes instead", () => {
    const made: Flow[] = [["A", "pump", "production", "MO1", "5"], ["MO1", "seal", "shipment", "ship", "10"]];
    const more: Flow[] = [["A", "pump", "production", "pump", "5"], ["pump", "seal", "lot", "own", "10"]];
    const names = { ...analysis.situation!.names, MO1: "MO/1", seal: "seal" };
    const factory = {
      ...analysis,
      situation: { ...analysis.situation!, intended: made, names },
      options: { items: [option("do_nothing", made, order("A", 5))] },
    } as unknown as Analysis;
    expect(supplyPath(factory, null)!.sources).toEqual([
      { id: "MO1", label: "MO/1", hit: true, parts: ["10 x seal from SHIP"], instead: [] },
    ]);
    const plan = supplyPath(factory, option("balanced", more, order("A", 0)))!;
    expect(plan.sources.find((s) => s.id === "pump")).toEqual(
      { id: "pump", label: "Making pump", hit: false, parts: ["10 x seal from LOT"], instead: [] },
    ); // prettier-ignore
    const bought: Flow[] = [made[0]!, ["MO1", "seal", "offer", "other", "10"]];
    const rescued = supplyPath(factory, option("balanced", bought, order("A", 0)))!;
    expect(rescued.sources).toEqual([
      { id: "MO1", label: "MO/1", hit: true, parts: ["10 x seal from Supplier"], instead: ["Supplier"] },
    ]);
  });

  it("says how many orders it leaves out, and is absent for cases without the data", () => {
    const many = { ...analysis, impact: outcome(...["A", "B", "C"].map((id) => order(id, 4))) };
    expect(supplyPath(many, null, 2)!.hidden).toBe(1);
    expect(supplyPath({ impact: analysis.impact }, null)).toBeNull();
  });
});

describe("the way of a case", () => {
  const at = (c: Partial<Case>) =>
    waypoints({ analysis: {}, plan: null, closure: null, attempts: [], ...c } as Case)
      .map((w) => `${w.name}:${w.state}`)
      .join(" ");

  it("is at the first thing that has not happened", () => {
    expect(at({ analysis: { impact: analysis.impact } })).toContain("Impact:passed Cause:here Options:ahead");
  });

  it("stays at the impact as long as nobody knows what is affected", () => {
    const impact = { ...analysis.impact!, unclear: true };
    expect(at({ analysis: { ...analysis, impact } })).toContain("Impact:here Cause:ahead Options:ahead");
  });

  it("ends at the decision if nothing was carried out", () => {
    const closure = { at: "", by: "", outcome: "dismissed", text: "" };
    expect(at({ closure })).not.toContain("Carried out");
    expect(at({ closure })).not.toContain("here");
    expect(at({ closure: { ...closure, outcome: "recovered" } })).toContain("Carried out:passed");
  });
});

describe("what comes first", () => {
  const of = (id: string, c: Partial<CaseSummary>) =>
    ({ id, needs: "decision", decide_by: null, if_nothing: none, detected_at: "", ...c }) as CaseSummary;

  it("is what is stuck, then the plan that stops working soonest, then what costs most", () => {
    const sorted = byUrgency([
      of("working", { needs: null, if_nothing: { amount: "9999", currency: "USD" } }),
      of("cheap", {}),
      of("costly", { if_nothing: { amount: "500", currency: "USD" } }),
      of("later", { decide_by: "2026-11-13T09:00:00Z" }),
      of("soon", { decide_by: "2026-11-12T09:00:00Z" }),
      of("stuck", { needs: "attention" }),
    ]);
    expect(sorted.map((c) => c.id)).toEqual(["stuck", "soon", "later", "costly", "cheap", "working"]);
  });

  it("says how long there is", () => {
    const now = Date.parse("2026-11-11T09:00:00Z");
    expect(timeLeft("2026-11-11T09:30:00Z", now)).toBe("less than an hour left");
    expect(timeLeft("2026-11-12T10:00:00Z", now)).toBe("25 hours left");
    expect(timeLeft("2026-11-20T10:00:00Z", now)).toBe("9 days left");
    expect(timeLeft("2026-11-11T08:59:00Z", now)).toBe("too late");
  });
});
