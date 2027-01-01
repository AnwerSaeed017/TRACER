import type { OrderOutcome, Outcome } from "../api";
import { startOfDay } from "../format";

const DAY = 86_400_000;

export type Scale = { at: (iso: string) => number; ticks: { iso: string; left: number }[] };

/** Maps dates to percent of the board's width, with whole days around everything shown. */
export function timeScale(dates: string[]): Scale {
  const times = dates.map((d) => Date.parse(d));
  const start = Math.min(...times) - DAY;
  const span = Math.max(Math.max(...times) + DAY - start, 4 * DAY);
  const at = (iso: string) => ((Date.parse(iso) - start) / span) * 100;
  const days = span / DAY;
  const step = [1, 2, 7, 14, 28].find((s) => days / s <= 8) ?? 56;
  const midnight = startOfDay(start) + DAY;
  const ticks = [];
  for (let t = midnight; t < start + span; t += step * DAY) {
    const iso = new Date(t).toISOString();
    ticks.push({ iso, left: at(iso) });
  }
  return { at, ticks };
}

export type OrderRow = { order: OrderOutcome; planned: OrderOutcome | undefined };

/** Every order with what happens to it: worst first, then by due date. */
export function orderRows(impact: Outcome, plan: Outcome | undefined): OrderRow[] {
  const planned = new Map(plan?.orders.map((o) => [o.id, o]));
  return impact.orders
    .map((order) => ({ order, planned: planned.get(order.id) }))
    .sort(
      (a, b) => b.order.late_days - a.order.late_days || a.order.due_at.localeCompare(b.order.due_at),
    );
}

export function lateness(o: OrderOutcome): string {
  if (o.complete_at === null) return "not delivered";
  return o.late_days === 0 ? "on time" : `${o.late_days} ${o.late_days === 1 ? "day" : "days"} late`;
}
