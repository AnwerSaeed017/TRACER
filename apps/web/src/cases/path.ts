import type { Analysis, Flow, Option } from "../api";
import { orderRows, type OrderRow } from "./scale";

/** What became of one planned delivery: late (kept, but its source is hit), lost (its source can
 *  no longer serve it or the plan gives it up), new (only in the plan) or kept. */
export type LinkState = "late" | "lost" | "new" | "kept";
export type Link = { source: string; order: string; state: LinkState; goods: string };
export type Source = { id: string; label: string; hit: boolean };
export type Path = { sources: Source[]; orders: OrderRow[]; links: Link[]; hidden: number };

/** How goods reach the orders that are hit: as intended, and with the option shown. */
export function supplyPath(analysis: Analysis, option: Option | null, most = 9): Path | null {
  const { situation, impact } = analysis;
  if (!situation?.names || !situation.intended || !impact) return null;
  const { names, intended } = situation;
  const hit = new Set(situation.hit);
  const asIs = analysis.options?.items.find((o) => o.strategy === "do_nothing");
  const shown = (option ?? asIs)?.flows ?? intended;
  const acts = option !== null && option.strategy !== "do_nothing";

  const together = (flows: Flow[]) => {
    const found = new Map<string, { order: string; source: string; goods: string[] }>();
    for (const [order, product, , source, quantity] of flows) {
      const key = `${order} ${source}`;
      const link = found.get(key) ?? { order, source, goods: [] };
      link.goods.push(`${quantity} x ${names[product] ?? "goods"}`);
      found.set(key, link);
    }
    return found;
  };
  const before = together(intended);
  const after = together(shown);
  const rows = orderRows(impact, option?.likely);
  const late = new Set(
    rows.filter(({ order, planned }) => (planned ?? order).late_days > 0).map((r) => r.order.id),
  );

  const links: Link[] = [];
  for (const [key, { order, source, goods }] of after)
    links.push({
      order,
      source,
      goods: goods.join(", "),
      state: !before.has(key) && acts ? "new" : hit.has(source) && late.has(order) ? "late" : "kept",
    });
  for (const [key, { order, source, goods }] of before)
    if (!after.has(key)) links.push({ order, source, goods: goods.join(", "), state: "lost" });

  const touched = new Set(links.filter((l) => l.state !== "kept").map((l) => l.order));
  const concerned = rows.filter(({ order }) => order.late_days > 0 || touched.has(order.id));
  const orders = concerned.slice(0, most);
  const place = new Map(orders.map(({ order }, i) => [order.id, i]));
  const kept = links.filter((l) => place.has(l.order));
  // Each source next to the orders it serves, so that few lines cross.
  const middle = (id: string) => {
    const at = kept.filter((l) => l.source === id).map((l) => place.get(l.order)!);
    return at.reduce((a, b) => a + b, 0) / at.length;
  };
  const sources = [...new Set(kept.map((l) => l.source))]
    .map((id) => ({ id, label: names[id] ?? "A source", hit: hit.has(id) }))
    .sort((a, b) => middle(a.id) - middle(b.id) || a.label.localeCompare(b.label));
  return { sources, orders, links: kept, hidden: concerned.length - orders.length };
}
