import { describe, expect, it } from "vitest";
import type { OrderOutcome } from "../api";
import { money, showTimesOf, startOfDay, value, words } from "../format";
import { lateness, orderRows, timeScale } from "./scale";

const order = (id: string, late_days: number, due_at = "2026-11-11T09:00:00Z"): OrderOutcome => ({
  id, label: id, customer: "", due_at, late_days, because: [], without_disruption: 0,
  complete_at: "2026-11-16T09:00:00Z", penalty: { amount: "0", currency: "USD" },
}); // prettier-ignore

describe("time scale", () => {
  it("begins a day when it begins at the company, wherever the reader is", () => {
    const noon = Date.parse("2026-11-05T12:00:00Z");
    for (const [zone, begins] of [
      ["Asia/Karachi", "2026-11-04T19:00:00.000Z"],
      ["America/Chicago", "2026-11-05T06:00:00.000Z"],
      ["UTC", "2026-11-05T00:00:00.000Z"],
    ] as const) {
      showTimesOf(zone);
      expect(new Date(startOfDay(noon)).toISOString()).toBe(begins);
    }
  });

  it("keeps every date inside the board and in order", () => {
    const { at, ticks } = timeScale(["2026-11-05T09:00:00Z", "2026-11-20T09:00:00Z"]);
    const [first, last] = [at("2026-11-05T09:00:00Z"), at("2026-11-20T09:00:00Z")];
    expect(first).toBeGreaterThan(0);
    expect(last).toBeLessThan(100);
    expect(first).toBeLessThan(last);
    expect(ticks.length).toBeGreaterThan(2);
    expect(ticks.length).toBeLessThanOrEqual(9);
  });

  it("works for a single moment", () => {
    expect(timeScale(["2026-11-05T09:00:00Z"]).ticks.length).toBeGreaterThan(0);
  });
});

it("puts the latest orders first and pairs them with the plan", () => {
  const penalty = { amount: "0", currency: "USD" };
  const impact = { late_orders: 2, penalty, orders: [order("a", 0), order("b", 5), order("c", 2)] };
  const plan = { late_orders: 0, penalty, orders: [order("b", 0)] };
  const rows = orderRows(impact, plan);
  expect(rows.map((r) => r.order.id)).toEqual(["b", "c", "a"]);
  expect(rows[0]!.planned && lateness(rows[0]!.planned)).toBe("on time");
  expect(rows[1]!.planned).toBeUndefined();
});

it("says so when an order is never completed", () => {
  expect(lateness({ ...order("a", 60), complete_at: null })).toBe("not delivered");
  expect(lateness(order("a", 1))).toBe("1 day late");
});

it("shows amounts and keys as people write them", () => {
  expect(money({ amount: "3000.00", currency: "USD" })).toBe("3,000 USD");
  expect(money({ amount: "12.50", currency: "USD" })).toBe("12.50 USD");
  expect(value({ amount: "5", unit: "EACH" })).toBe("5 each");
  expect(words("PASSES_THROUGH")).toBe("Passes through");
});
