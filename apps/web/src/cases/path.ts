import type { Analysis, Flow, Option } from "../api";
import { orderRows, type OrderRow } from "./scale";

/** What became of one planned delivery: late (kept, but its source is hit), lost (its source can
 *  no longer serve it or the plan gives it up), new (only in the plan) or kept. */
export type LinkState = "late" | "lost" | "new" | "kept";
export type Link = { source: string; order: string; state: LinkState; goods: string };
/** ``parts``: what goes into something made here, and from where; ``instead``: where the plan gets it now. */
export type Source = { id: string; label: string; hit: boolean; parts: string[]; instead: string[] };
export type Path = { sources: Source[]; orders: OrderRow[]; links: Link[]; hidden: number };

/** What goes into each thing that is made here. */
function partsOf(flows: Flow[]): Map<string, Flow[]> {
  const makers = new Set(flows.filter((f) => f[2] === "production").map((f) => f[3]));
  const parts = new Map<string, Flow[]>();
  for (const flow of flows) {
    if (!makers.has(flow[0])) continue;
    const known = parts.get(flow[0]);
    if (known) known.push(flow);
    else parts.set(flow[0], [flow]);
  }
  return parts;
}

/** What is made here is hit when one of its components is, through any number of steps. */
function spread(hit: Set<string>, parts: Map<string, Flow[]>): Set<string> {
  for (let before = -1; before !== hit.size; ) {
    before = hit.size;
    for (const [made, needs] of parts) if (needs.some((f) => hit.has(f[3]))) hit.add(made);
  }
  return hit;
}

/** How goods reach the orders that are hit: as intended, and with the option shown. */
export function supplyPath(analysis: Analysis, option: Option | null, most = 9): Path | null {
  const { situation, impact } = analysis;
  if (!situation?.names || !situation.intended || !impact) return null;
  const { names, intended } = situation;
  const hit = new Set(situation.hit);
  const asIs = analysis.options?.items.find((o) => o.strategy === "do_nothing");
  const shown = (option ?? asIs)?.flows ?? intended;
  const acts = option !== null && option.strategy !== "do_nothing";

  const parts = partsOf(shown);
  const intendedParts = partsOf(intended);
  // A production that only the plan starts has no number yet: it goes by its product.
  const extra = new Set(shown.filter((f) => f[2] === "production" && f[3] === f[1]).map((f) => f[3]));
  spread(hit, parts);
  // What the plan rescues was hit all the same: the line from the cause stays.
  const struck = spread(new Set(hit), intendedParts);
  const instead = (id: string) => {
    const usual = new Set((intendedParts.get(id) ?? []).map((f) => f[3]));
    const now = (parts.get(id) ?? []).map((f) => f[3]);
    return acts && usual.size > 0 ? [...new Set(now)].filter((s) => !usual.has(s)).map(label) : [];
  };
  const label = (id: string) => (extra.has(id) ? `Making ${names[id]}` : (names[id] ?? "A source"));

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
    .map((id) => ({
      id,
      label: label(id),
      hit: struck.has(id),
      parts: (parts.get(id) ?? []).map((f) => `${f[4]} x ${names[f[1]] ?? "goods"} from ${label(f[3])}`),
      instead: instead(id),
    }))
    .sort((a, b) => middle(a.id) - middle(b.id) || a.label.localeCompare(b.label));
  return { sources, orders, links: kept, hidden: concerned.length - orders.length };
}
