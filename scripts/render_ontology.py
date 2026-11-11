"""Render a TRACER ontology as a self-contained, interactive HTML page.

    uv run python scripts/render_ontology.py                      # the core ontology (from code)
    uv run python scripts/render_ontology.py --tenant <uuid>      # a tenant's resolved ontology (DB)
    uv run python scripts/render_ontology.py --out build/x.html

The page is generated from the ontology itself, so it can never drift from it. No network
access is needed to view it: everything (data, styles, layout code) is inside the file.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from tracer.modules.knowledge.domain.attributes import AttributeDefinition
from tracer.modules.knowledge.domain.core_ontology import CORE_ONTOLOGY
from tracer.modules.knowledge.domain.ontology import OntologyPackageId, PublishedPackage
from tracer.modules.knowledge.domain.resolved import ResolvedOntology

DEFAULT_OUT = Path("build/ontology.html")


def _attribute(a: AttributeDefinition, inherited_from: str | None = None) -> dict[str, Any]:
    constraints = {
        k: v for k, v in a.to_json().items() if k not in {"type", "required", "description"}
    }
    return {
        "name": a.name,
        "type": a.type.value,
        "required": a.required,
        "constraints": constraints,
        "description": a.description,
        "inherited_from": inherited_from,
    }


def ontology_data(ontology: ResolvedOntology, title: str) -> dict[str, Any]:
    types = []
    for key in sorted(ontology.entity_type_keys):
        resolved = ontology.entity_type(key)
        own = {a.name for a in resolved.definition.attributes}
        attributes = []
        for name, definition in resolved.attributes.items():
            origin = None
            if name not in own:
                origin = next(
                    (
                        anc
                        for anc in resolved.ancestors
                        if name in {a.name for a in ontology.entity_type(anc).definition.attributes}
                    ),
                    "extension",
                )
            attributes.append(_attribute(definition, origin))
        types.append(
            {
                "key": key,
                "name": resolved.definition.display_name,
                "description": resolved.definition.description,
                "parent": resolved.definition.parent,
                "ancestors": list(resolved.ancestors),
                "abstract": resolved.abstract,
                "deprecated": resolved.definition.deprecated,
                "namespace": key.split(".")[0] if "." in key else None,
                "attributes": attributes,
            }
        )
    relations = []
    for key in sorted(ontology.relation_type_keys):
        definition = ontology.relation_type(key).definition
        relations.append(
            {
                "key": key,
                "name": definition.display_name,
                "description": definition.description,
                "sources": sorted(definition.source_types),
                "targets": sorted(definition.target_types),
                "deprecated": definition.deprecated,
                "attributes": [_attribute(a) for a in definition.attributes],
            }
        )
    return {
        "title": title,
        "packages": [p.label() for p in ontology.packages],
        "snapshot": str(ontology.snapshot_id),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "types": types,
        "relations": relations,
    }


def core_ontology() -> ResolvedOntology:
    package = PublishedPackage(
        OntologyPackageId.new(), 1, CORE_ONTOLOGY, datetime.now(UTC), "render"
    )
    return ResolvedOntology([package])


async def tenant_ontology(tenant: UUID) -> ResolvedOntology:
    from tracer.bootstrap.composition_root import build_container  # needs a DB
    from tracer.platform.configuration.settings import load_settings
    from tracer.shared.identifiers import TenantId

    container = build_container(load_settings())
    try:
        return await container.ontology_registry.resolve_for_tenant(TenantId(tenant))
    finally:
        await container.aclose()


def render(data: dict[str, Any]) -> str:
    # "</" is escaped so no value can close the <script> element early.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.replace("__DATA__", payload).replace("__TITLE__", data["title"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--tenant", type=UUID, help="render this tenant's resolved ontology (needs the DB)"
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    if args.tenant is None:
        ontology, title = core_ontology(), "TRACER core ontology"
    else:
        ontology, title = (
            asyncio.run(tenant_ontology(args.tenant)),
            f"Tenant {args.tenant} ontology",
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(ontology_data(ontology, title)), encoding="utf-8")
    sys.stdout.write(f"wrote {args.out.resolve()}\n")
    return 0


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root {
  --bg: #f7f7f5; --panel: #ffffff; --ink: #1d1f24; --muted: #6b7079; --line: #d9dbe0;
  --node: #ffffff; --node-ink: #1d1f24; --accent: #2f6fdb; --accent-soft: #e6eefc;
  --abstract: #8a6d1f; --inherit: #9a9fa8; --edge: #5b6270; --chip: #eef0f3; --warn: #b2402f;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #15171b; --panel: #1d2026; --ink: #e8e9ec; --muted: #9aa0aa; --line: #343842;
    --node: #23272e; --node-ink: #e8e9ec; --accent: #7aa7ff; --accent-soft: #233150;
    --abstract: #d9b45a; --inherit: #6c727d; --edge: #a3a9b4; --chip: #2a2e36; --warn: #ff8a75;
  }
}
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; background: var(--bg); color: var(--ink);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
header { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; padding: 12px 16px;
  border-bottom: 1px solid var(--line); background: var(--panel); }
header h1 { font-size: 16px; margin: 0; }
header .meta { color: var(--muted); font-size: 12px; }
header input { margin-left: auto; padding: 6px 10px; border: 1px solid var(--line); border-radius: 6px;
  background: var(--bg); color: var(--ink); min-width: 200px; }
main { display: grid; grid-template-columns: 1fr 360px; height: calc(100% - 57px); }
#canvas { position: relative; overflow: hidden; }
svg { width: 100%; height: 100%; cursor: grab; display: block; }
svg.panning { cursor: grabbing; }
.node rect { fill: var(--node); stroke: var(--line); stroke-width: 1.5; rx: 8; }
.node text { fill: var(--node-ink); font-size: 12px; font-weight: 600; pointer-events: none; }
.node .sub { font-weight: 400; fill: var(--muted); font-size: 10px; }
.node.abstract rect { stroke: var(--abstract); stroke-dasharray: 5 3; }
.node.deprecated { opacity: .45; }
.node.tenant rect { stroke: var(--accent); }
.node.selected rect, .node:hover rect { stroke: var(--accent); stroke-width: 2.5; }
.node { cursor: pointer; }
.edge path { fill: none; stroke: var(--edge); stroke-width: 1.3; }
.edge text { fill: var(--muted); font-size: 10px; cursor: pointer; paint-order: stroke;
  stroke: var(--bg); stroke-width: 4px; }
.edge.inherit path { stroke: var(--inherit); stroke-dasharray: 4 3; }
.edge.selected path { stroke: var(--accent); stroke-width: 2.4; }
.edge.selected text { fill: var(--accent); }
.dim { opacity: .15; }
aside { border-left: 1px solid var(--line); background: var(--panel); overflow-y: auto; padding: 16px; }
aside h2 { font-size: 15px; margin: 0 0 2px; }
aside .key { font-family: ui-monospace, Consolas, monospace; color: var(--muted); font-size: 12px; }
aside p { color: var(--muted); margin: 8px 0 12px; }
aside h3 { font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: var(--muted);
  margin: 16px 0 6px; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
td { padding: 5px 4px; border-top: 1px solid var(--line); vertical-align: top; }
td.n { font-family: ui-monospace, Consolas, monospace; }
.chip { display: inline-block; padding: 1px 6px; border-radius: 10px; background: var(--chip);
  font-size: 11px; margin: 1px 2px 1px 0; }
.chip.req { background: var(--accent-soft); color: var(--accent); }
.chip.inh { color: var(--muted); }
.badge { font-size: 11px; padding: 1px 6px; border-radius: 4px; margin-left: 6px; border: 1px solid; }
.badge.abstract { color: var(--abstract); } .badge.deprecated { color: var(--warn); }
a.link { color: var(--accent); cursor: pointer; text-decoration: none; }
a.link:hover { text-decoration: underline; }
.legend { font-size: 12px; color: var(--muted); }
.legend div { margin: 4px 0; }
.hint { color: var(--muted); font-size: 12px; }
@media (max-width: 760px) { main { grid-template-columns: 1fr; grid-template-rows: 60% 40%; }
  aside { border-left: 0; border-top: 1px solid var(--line); } }
</style>
</head>
<body>
<header>
  <h1 id="title"></h1>
  <span class="meta" id="meta"></span>
  <input id="search" type="search" placeholder="Filter types and relations..." aria-label="Filter">
</header>
<main>
  <div id="canvas"><svg id="graph" role="img" aria-label="Ontology graph"></svg></div>
  <aside id="panel"></aside>
</main>
<script>
const DATA = __DATA__;
const NS = "http://www.w3.org/2000/svg";
const svg = document.getElementById("graph");
const panel = document.getElementById("panel");
document.getElementById("title").textContent = DATA.title;
document.getElementById("meta").textContent =
  `${DATA.types.length} types · ${DATA.relations.length} relations · ${DATA.packages.join(" + ")}`;

const W = 150, H = 40;
const types = new Map(DATA.types.map(t => [t.key, t]));
const nodes = DATA.types.map((t, i) => {
  const a = (2 * Math.PI * i) / DATA.types.length;
  return { key: t.key, t, x: Math.cos(a) * 320, y: Math.sin(a) * 240, vx: 0, vy: 0 };
});
const byKey = new Map(nodes.map(n => [n.key, n]));
const links = [];
for (const r of DATA.relations)
  for (const s of r.sources) for (const t of r.targets) links.push({ kind: "rel", r, s: byKey.get(s), t: byKey.get(t) });
for (const t of DATA.types)
  if (t.parent) links.push({ kind: "inherit", s: byKey.get(t.key), t: byKey.get(t.parent) });

// --- a small force layout: repulsion between all nodes, springs along links, gentle centring
for (let step = 0; step < 600; step++) {
  const cool = 1 - step / 600;
  for (const a of nodes) for (const b of nodes) {
    if (a === b) continue;
    let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 0.01;
    const f = 90000 / d2;
    const d = Math.sqrt(d2); a.vx += (dx / d) * f * 0.02; a.vy += (dy / d) * f * 0.02;
  }
  for (const l of links) {
    if (l.s === l.t) continue;
    const dx = l.t.x - l.s.x, dy = l.t.y - l.s.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
    const rest = l.kind === "inherit" ? 120 : 210, f = (d - rest) * 0.01;
    l.s.vx += (dx / d) * f; l.s.vy += (dy / d) * f; l.t.vx -= (dx / d) * f; l.t.vy -= (dy / d) * f;
  }
  for (const n of nodes) {
    n.vx -= n.x * 0.002; n.vy -= n.y * 0.003;
    n.x += Math.max(-30, Math.min(30, n.vx)) * cool; n.y += Math.max(-30, Math.min(30, n.vy)) * cool;
    n.vx *= 0.6; n.vy *= 0.6;
  }
}

const el = (name, attrs = {}, parent) => {
  const e = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
};
const defs = el("defs", {}, svg);
const marker = (id, cls, hollow) => {
  const m = el("marker", { id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, orient: "auto-start-reverse" }, defs);
  el("path", { d: "M0,0 L10,5 L0,10 z", style: hollow ? "fill:var(--bg);stroke:var(--inherit)" : "fill:var(--edge)" }, m);
};
marker("arrow", "rel", false); marker("triangle", "inherit", true);
const view = el("g", {}, svg);
const edgeLayer = el("g", {}, view), nodeLayer = el("g", {}, view);

// boundary point of a node box in the direction of (dx, dy)
const edgePoint = (n, dx, dy) => {
  const sx = Math.abs(dx) > 1e-6 ? (W / 2) / Math.abs(dx) : Infinity;
  const sy = Math.abs(dy) > 1e-6 ? (H / 2) / Math.abs(dy) : Infinity;
  const s = Math.min(sx, sy); return [n.x + dx * s, n.y + dy * s];
};
const pairCount = new Map();
function draw() {
  edgeLayer.textContent = ""; nodeLayer.textContent = ""; pairCount.clear();
  for (const l of links) {
    const g = el("g", { class: `edge ${l.kind}` }, edgeLayer); l.g = g;
    const path = el("path", { "marker-end": `url(#${l.kind === "inherit" ? "triangle" : "arrow"})` }, g);
    let label = [0, 0];
    if (l.s === l.t) {                       // self relation: a loop above the box
      const x = l.s.x, y = l.s.y - H / 2;
      path.setAttribute("d", `M${x - 30},${y} C${x - 60},${y - 70} ${x + 60},${y - 70} ${x + 30},${y}`);
      label = [x, y - 58];
    } else {
      const key = [l.s.key, l.t.key].sort().join("|"), k = pairCount.get(key) || 0; pairCount.set(key, k + 1);
      const dx = l.t.x - l.s.x, dy = l.t.y - l.s.y, d = Math.hypot(dx, dy) || 1;
      const [x1, y1] = edgePoint(l.s, dx / d, dy / d), [x2, y2] = edgePoint(l.t, -dx / d, -dy / d);
      const bend = k * 26, mx = (x1 + x2) / 2 - (dy / d) * bend, my = (y1 + y2) / 2 + (dx / d) * bend;
      path.setAttribute("d", `M${x1},${y1} Q${mx},${my} ${x2},${y2}`);
      label = [mx, my];
    }
    if (l.kind === "rel") {
      const t = el("text", { x: label[0], y: label[1], "text-anchor": "middle" }, g);
      t.textContent = l.r.key; t.addEventListener("click", e => { e.stopPropagation(); showRelation(l.r.key); });
    }
  }
  for (const n of nodes) {
    const t = n.t;
    const g = el("g", { class: `node${t.abstract ? " abstract" : ""}${t.deprecated ? " deprecated" : ""}${t.namespace ? " tenant" : ""}`,
      transform: `translate(${n.x - W / 2},${n.y - H / 2})`, tabindex: 0 }, nodeLayer);
    n.g = g;
    el("rect", { width: W, height: H }, g);
    const a = el("text", { x: W / 2, y: 17, "text-anchor": "middle" }, g); a.textContent = t.key;
    const b = el("text", { x: W / 2, y: 31, "text-anchor": "middle", class: "sub" }, g);
    b.textContent = `${t.attributes.length} attributes${t.abstract ? " · abstract" : ""}`;
    g.addEventListener("click", e => { e.stopPropagation(); showType(t.key); });
    g.addEventListener("keydown", e => { if (e.key === "Enter") showType(t.key); });
    g.addEventListener("pointerdown", e => startDrag(e, n));
  }
  applySelection();
}

// --- pan, zoom and node dragging
let zoom = 1, panX = 0, panY = 0, selected = null;
function fit() {
  const xs = nodes.map(n => n.x), ys = nodes.map(n => n.y), r = svg.getBoundingClientRect();
  const minX = Math.min(...xs) - W, maxX = Math.max(...xs) + W, minY = Math.min(...ys) - H * 2, maxY = Math.max(...ys) + H;
  zoom = Math.min(r.width / (maxX - minX), r.height / (maxY - minY), 1.4);
  panX = r.width / 2 - zoom * (minX + maxX) / 2; panY = r.height / 2 - zoom * (minY + maxY) / 2; transform();
}
const transform = () => view.setAttribute("transform", `translate(${panX},${panY}) scale(${zoom})`);
svg.addEventListener("wheel", e => {
  e.preventDefault(); const r = svg.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
  const z = Math.max(0.25, Math.min(3, zoom * (e.deltaY < 0 ? 1.12 : 1 / 1.12)));
  panX = mx - (mx - panX) * (z / zoom); panY = my - (my - panY) * (z / zoom); zoom = z; transform();
}, { passive: false });
let drag = null;
svg.addEventListener("pointerdown", e => { if (!drag) { drag = { pan: true, x: e.clientX, y: e.clientY, px: panX, py: panY }; svg.classList.add("panning"); } });
function startDrag(e, n) { e.stopPropagation(); drag = { node: n, x: e.clientX, y: e.clientY, nx: n.x, ny: n.y }; }
window.addEventListener("pointermove", e => {
  if (!drag) return;
  if (drag.pan) { panX = drag.px + e.clientX - drag.x; panY = drag.py + e.clientY - drag.y; transform(); }
  else { drag.node.x = drag.nx + (e.clientX - drag.x) / zoom; drag.node.y = drag.ny + (e.clientY - drag.y) / zoom; draw(); }
});
window.addEventListener("pointerup", () => { drag = null; svg.classList.remove("panning"); });
svg.addEventListener("click", () => { selected = null; applySelection(); showOverview(); });

// --- selection and the side panel
function applySelection() {
  const q = document.getElementById("search").value.trim().toLowerCase();
  const match = n => !q || n.key.toLowerCase().includes(q) || n.t.name.toLowerCase().includes(q);
  for (const n of nodes) {
    let on = match(n);
    if (selected?.type) on = n.key === selected.type || links.some(l => (l.s === n || l.t === n) && (l.s.key === selected.type || l.t.key === selected.type));
    if (selected?.rel) on = links.some(l => l.r?.key === selected.rel && (l.s === n || l.t === n));
    n.g.classList.toggle("dim", !on); n.g.classList.toggle("selected", n.key === selected?.type);
  }
  for (const l of links) {
    let on = !q || l.s.key.toLowerCase().includes(q) || l.t.key.toLowerCase().includes(q) || (l.r && l.r.key.toLowerCase().includes(q));
    if (selected?.type) on = l.s.key === selected.type || l.t.key === selected.type;
    if (selected?.rel) on = l.r?.key === selected.rel;
    l.g.classList.toggle("dim", !on); l.g.classList.toggle("selected", !!selected?.rel && l.r?.key === selected.rel);
  }
}
document.getElementById("search").addEventListener("input", () => { selected = null; applySelection(); });

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const typeLink = k => `<a class="link" data-type="${esc(k)}">${esc(k)}</a>`;
const relLink = k => `<a class="link" data-rel="${esc(k)}">${esc(k)}</a>`;
function constraintText(c) {
  return Object.entries(c).map(([k, v]) => `<span class="chip">${esc(k)}: ${esc(Array.isArray(v) ? v.join(", ") : v)}</span>`).join("");
}
function attributeTable(attrs) {
  if (!attrs.length) return `<p>No attributes.</p>`;
  return `<table>${attrs.map(a => `<tr><td class="n">${esc(a.name)}</td><td>
    <span class="chip">${esc(a.type)}</span>${a.required ? '<span class="chip req">required</span>' : ""}
    ${a.inherited_from ? `<span class="chip inh">from ${esc(a.inherited_from)}</span>` : ""}
    ${constraintText(a.constraints)}${a.description ? `<div class="hint">${esc(a.description)}</div>` : ""}</td></tr>`).join("")}</table>`;
}
function wire() {
  panel.querySelectorAll("[data-type]").forEach(a => a.addEventListener("click", () => showType(a.dataset.type)));
  panel.querySelectorAll("[data-rel]").forEach(a => a.addEventListener("click", () => showRelation(a.dataset.rel)));
}
function showType(key) {
  const t = types.get(key); selected = { type: key }; applySelection();
  const out = DATA.relations.filter(r => r.sources.some(s => s === key || t.ancestors.includes(s)));
  const inc = DATA.relations.filter(r => r.targets.some(s => s === key || t.ancestors.includes(s)));
  const subs = DATA.types.filter(x => x.parent === key).map(x => typeLink(x.key));
  panel.innerHTML = `<h2>${esc(t.name)}${t.abstract ? '<span class="badge abstract">abstract</span>' : ""}${t.deprecated ? '<span class="badge deprecated">deprecated</span>' : ""}</h2>
    <div class="key">${esc(t.key)}</div><p>${esc(t.description) || "No description."}</p>
    ${t.ancestors.length ? `<h3>Is a</h3>${t.ancestors.map(typeLink).join(" → ")}` : ""}
    ${subs.length ? `<h3>Subtypes</h3>${subs.join(", ")}` : ""}
    <h3>Attributes (${t.attributes.length})</h3>${attributeTable(t.attributes)}
    <h3>Outgoing relations</h3>${out.length ? out.map(r => `<div>${relLink(r.key)} → ${r.targets.map(typeLink).join(", ")}</div>`).join("") : "<p>None.</p>"}
    <h3>Incoming relations</h3>${inc.length ? inc.map(r => `<div>${r.sources.map(typeLink).join(", ")} → ${relLink(r.key)}</div>`).join("") : "<p>None.</p>"}`;
  wire();
}
function showRelation(key) {
  const r = DATA.relations.find(x => x.key === key); selected = { rel: key }; applySelection();
  panel.innerHTML = `<h2>${esc(r.name)}${r.deprecated ? '<span class="badge deprecated">deprecated</span>' : ""}</h2>
    <div class="key">${esc(r.key)}</div><p>${esc(r.description) || "No description."}</p>
    <h3>From</h3>${r.sources.map(typeLink).join(", ")} <span class="hint">(and their subtypes)</span>
    <h3>To</h3>${r.targets.map(typeLink).join(", ")} <span class="hint">(and their subtypes)</span>
    <h3>Attributes (${r.attributes.length})</h3>${attributeTable(r.attributes)}`;
  wire();
}
function showOverview() {
  panel.innerHTML = `<h2>${esc(DATA.title)}</h2>
    <p>Click a type or a relation label for details. Drag boxes to rearrange; scroll to zoom; drag the background to pan.</p>
    <h3>Packages</h3>${DATA.packages.map(p => `<div class="key">${esc(p)}</div>`).join("")}
    <div class="hint">snapshot ${esc(DATA.snapshot)} · generated ${esc(DATA.generated_at)}</div>
    <h3>Legend</h3><div class="legend">
      <div>▭ entity type · <span style="color:var(--abstract)">dashed gold</span> = abstract (no instances)</div>
      <div>→ relation (accepts subtypes at both ends)</div>
      <div>⇢ dashed arrow with hollow head = "is a" (type inheritance)</div>
      <div><span style="color:var(--accent)">blue border</span> = tenant or industry extension · faded = deprecated</div></div>
    <h3>Entity types</h3>${DATA.types.map(t => typeLink(t.key)).join(", ")}
    <h3>Relations</h3>${DATA.relations.map(r => relLink(r.key)).join(", ")}`;
  wire();
}
draw(); fit(); showOverview();
window.addEventListener("resize", fit);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    raise SystemExit(main())
