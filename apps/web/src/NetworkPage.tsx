import { useEffect, useState, type FormEvent } from "react";
import type { Edge, Neighbourhood, Node, Ontology } from "./api";
import { useOpenDocument, type PageProps } from "./App";
import { moment, value, plural, words } from "./format";
import { useApi } from "./useApi";

const ROW = 34;
const HEAD = 30;
const SIDE = 270;
const CENTER = { left: 350, width: 220 };
const WIDTH = CENTER.left * 2 + CENTER.width;

export function NetworkPage({ id }: PageProps) {
  const [query, setQuery] = useState("");
  const [type, setType] = useState("");
  const ontology = useApi<Ontology>("/ontology");
  const params = new URLSearchParams({ limit: "100" });
  if (query) params.set("q", query);
  if (type) params.set("type", type);
  const found = useApi<{ items: Node[]; certainty: string | null }>(
    query || type ? `/graph/nodes?${params}` : null,
  );
  // An exact code or name needs no second click.
  const exact = found.data?.certainty === "resolved" ? found.data.items[0]?.id : undefined;
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const asked = String(new FormData(event.currentTarget).get("q")).trim();
    if (asked === query && !type && exact) location.hash = `#/network/${exact}`; // found before
    setQuery(asked);
    setType("");
  };
  const list = (kind: string) => {
    setQuery("");
    setType(kind);
  };
  useEffect(() => {
    if (exact) location.hash = `#/network/${exact}`;
  }, [exact]);
  const kinds = ontology.data?.entity_types.filter((t) => !t.abstract) ?? [];

  return (
    <div className="network">
      <aside aria-label="Find">
        <form className="finder" onSubmit={search}>
          <input name="q" aria-label="Code or name" placeholder="Supplier, order, product" />
          <button>Find</button>
        </form>
        <label>
          Or browse by type
          <select value={type} onChange={(event) => list(event.target.value)}>
            <option value="">Choose a type</option>
            {kinds.map((t) => (
              <option key={t.key} value={t.key}>
                {t.name}
              </option>
            ))}
          </select>
        </label>
        {found.error && <p className="problem">{found.error}</p>}
        {found.data?.certainty === "ambiguous" && (
          <p className="hint">No exact match. These are similar:</p>
        )}
        {found.data?.items.length === 0 && <p className="hint">Nothing found.</p>}
        <ul className="queue">
          {found.data?.items.map((n) => (
            <li key={n.id}>
              <a href={`#/network/${n.id}`} aria-current={n.id === id ? "true" : undefined}>
                <strong>{n.label}</strong>
                <span>
                  {words(n.type)} {n.keys[0]?.split(":").slice(1).join(":")}
                </span>
              </a>
            </li>
          ))}
        </ul>
      </aside>
      {id ? (
        <Around key={id} id={id} />
      ) : (
        <Chain chosen={type} onList={list} />
      )}
    </div>
  );
}

/** How goods flow through a company, from where they come to who waits for them. */
const STAGES: [string, string[]][] = [
  ["Where goods come from", ["SUPPLIER", "FACTORY", "PRODUCT"]],
  ["On the way", ["SHIPMENT", "CARRIER", "PORT"]],
  ["In stock", ["WAREHOUSE", "INVENTORY_LOT", "ALLOCATION"]],
  ["Made here", ["PRODUCTION_ORDER", "WORK_CENTER"]],
  ["Who waits for them", ["CUSTOMER_ORDER", "CUSTOMER"]],
];

function Chain({ chosen, onList }: { chosen: string; onList: (type: string) => void }) {
  const { data, error } = useApi<Record<string, number>>("/graph/counts");
  const known = STAGES.flatMap(([, types]) => types);
  const more = Object.keys(data ?? {}).filter((type) => !known.includes(type));
  const stages = [...STAGES, ["Everything else", more] as (typeof STAGES)[0]].filter(
    ([, types]) => types.some((type) => !data || data[type]),
  );
  return (
    <main className="sheet wide">
      <h1>Supply network</h1>
      <p className="lead">
        Each thing knows what it is connected to, since when, and which document says so. Open
        one kind of thing, or find something by its code or name.
      </p>
      {error && <p className="problem">{error}</p>}
      {stages.length === 0 && (
        <p>
          Nothing is known yet. <a href="#/data">Bring your lists</a>
        </p>
      )}
      <ol className="chain">
        {stages.map(([stage, types]) => (
          <li key={stage}>
            <h2>{stage}</h2>
            {types.filter((type) => !data || data[type]).map((type) => (
              <button
                key={type}
                aria-pressed={type === chosen}
                onClick={() => onList(type)}
              >
                <b>{data ? (data[type] ?? 0).toLocaleString("en") : ""}</b>{" "}
                {data?.[type] === 1 ? words(type) : plural(words(type))}
              </button>
            ))}
          </li>
        ))}
      </ol>
    </main>
  );
}

function Around({ id }: { id: string }) {
  const [valid, setValid] = useState("");
  const [known, setKnown] = useState("");
  const [edge, setEdge] = useState<string | null>(null);
  const params = new URLSearchParams({ depth: "1" });
  if (valid) params.set("valid_at", new Date(valid).toISOString());
  if (known) params.set("known_at", new Date(known).toISOString());
  const { data, error } = useApi<Neighbourhood>(`/graph/nodes/${id}?${params}`);
  if (!data) return <main className="empty">{error && <p className="problem">{error}</p>}</main>;
  const chosen = data.edges.find((e) => e.id === edge);
  const c = data.center;
  return (
    <main className="sheet wide">
      <h1>{c.label}</h1>
      <p className="lead">
        {words(c.type)}
        {c.keys.length > 0 && `, known as ${c.keys.join(", ")}`}
      </p>
      <div className="asof">
        <label>
          As it was on
          <input type="datetime-local" value={valid} onChange={(e) => setValid(e.target.value)} />
        </label>
        <label>
          As we believed on
          <input type="datetime-local" value={known} onChange={(e) => setKnown(e.target.value)} />
        </label>
        {(valid || known) && (
          <button
            className="quiet"
            onClick={() => {
              setValid("");
              setKnown("");
            }}
          >
            Back to now
          </button>
        )}
      </div>
      {error && <p className="problem">{error}</p>}
      {data.edges.length === 0 ? (
        <p>No connections were known {known || valid ? "at that time" : "yet"}.</p>
      ) : (
        <Map data={data} edge={edge} onEdge={setEdge} />
      )}
      {data.truncated && <p className="problem">There are more connections than can be shown.</p>}
      {chosen && <EdgeFacts edge={chosen} data={data} />}
      {Object.keys(c.properties).length > 0 && (
        <section>
          <h2>Details</h2>
          <Properties of={c.properties} />
        </section>
      )}
    </main>
  );
}

type Group = { relation: string; items: { edge: Edge; node: Node }[] };

function grouped(data: Neighbourhood, side: "source" | "target"): Group[] {
  const nodes = new globalThis.Map(data.nodes.map((n) => [n.id, n]));
  const other = side === "source" ? "target" : "source";
  const groups = new globalThis.Map<string, Group>();
  for (const edge of data.edges) {
    const node = nodes.get(edge[other]);
    if (edge[side] !== data.center.id || !node) continue;
    const group = groups.get(edge.relation) ?? { relation: edge.relation, items: [] };
    group.items.push({ edge, node });
    groups.set(edge.relation, group);
  }
  for (const group of groups.values()) group.items.sort((a, b) => a.node.label.localeCompare(b.node.label));
  return [...groups.values()].sort((a, b) => a.relation.localeCompare(b.relation));
}

const height = (groups: Group[]) =>
  groups.reduce((sum, g) => sum + HEAD + g.items.length * ROW + 10, 0);

/** What points at this entity on the left, what it points at on the right. */
function Map(props: { data: Neighbourhood; edge: string | null; onEdge: (id: string) => void }) {
  const incoming = grouped(props.data, "target");
  const outgoing = grouped(props.data, "source");
  const total = Math.max(height(incoming), height(outgoing), 90);
  const middle = total / 2;

  const side = (groups: Group[], right: boolean) => {
    let y = (total - height(groups)) / 2;
    return groups.map((group) => {
      const top = y;
      y += HEAD + group.items.length * ROW + 10;
      return { group, top, right };
    });
  };
  const blocks = [...side(incoming, false), ...side(outgoing, true)];
  const from = (right: boolean) => (right ? CENTER.left + CENTER.width : CENTER.left);
  const to = (right: boolean) => (right ? WIDTH - SIDE : SIDE);

  return (
    <div className="mapbox">
      <div className="map" style={{ width: WIDTH, height: total }}>
        <svg width={WIDTH} height={total} aria-hidden="true">
          {blocks.flatMap(({ group, top, right }) =>
            group.items.map(({ edge }, i) => {
              const y = top + HEAD + i * ROW + ROW / 2 - 2;
              const [a, b] = [from(right), to(right)];
              const bend = (a + b) / 2;
              return (
                <path
                  key={edge.id}
                  className={`${edge.status} ${edge.id === props.edge ? "chosen" : ""}`}
                  d={`M${a} ${middle} C${bend} ${middle} ${bend} ${y} ${b} ${y}`}
                />
              );
            }),
          )}
        </svg>
        <div className="center" style={{ left: CENTER.left, width: CENTER.width, top: middle - 22 }}>
          {props.data.center.label}
        </div>
        {blocks.map(({ group, top, right }) => (
          <div
            key={group.relation + right}
            className="group"
            style={{ top, width: SIDE, [right ? "right" : "left"]: 0 }}
          >
            <h3>{words(group.relation)}</h3>
            {group.items.map(({ edge, node }) => (
              <div key={edge.id} className="neighbour">
                <a href={`#/network/${node.id}`}>{node.label}</a>
                <button
                  className="quiet"
                  aria-pressed={edge.id === props.edge}
                  onClick={() => props.onEdge(edge.id)}
                >
                  Source
                </button>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

const STATUS: Record<string, string> = {
  observed: "Stated by a source",
  verified: "Confirmed",
  inferred: "Suggested, not confirmed",
  disputed: "Disputed: sources disagree",
};

function EdgeFacts({ edge, data }: { edge: Edge; data: Neighbourhood }) {
  const openDocument = useOpenDocument();
  const label = (id: string) => data.nodes.find((n) => n.id === id)?.label ?? "?";
  return (
    <section className="facts">
      <h2>
        {label(edge.source)} {words(edge.relation).toLowerCase()} {label(edge.target)}
      </h2>
      <dl>
        <dt>Standing</dt>
        <dd>
          {STATUS[edge.status] ?? words(edge.status)}
          {edge.confidence && `, confidence ${edge.confidence}`}
        </dd>
        <dt>True</dt>
        <dd>
          {edge.valid_from ? `from ${moment(edge.valid_from)}` : "always"}
          {edge.valid_to && ` until ${moment(edge.valid_to)}`}
        </dd>
        <dt>Known since</dt>
        <dd>{moment(edge.recorded_from)}</dd>
        <dt>Source</dt>
        <dd>
          {edge.evidence.map((id, i) => (
            <span key={id}>
              {i > 0 && ", "}
              <button className="link" onClick={() => openDocument(id)}>
                Open document{edge.evidence.length > 1 ? ` ${i + 1}` : ""}
              </button>
            </span>
          ))}
        </dd>
      </dl>
      <Properties of={edge.properties} />
    </section>
  );
}

function Properties({ of }: { of: Record<string, unknown> }) {
  return (
    <dl>
      {Object.entries(of).map(([key, v]) => (
        <div key={key}>
          <dt>{words(key)}</dt>
          <dd>{value(v)}</dd>
        </div>
      ))}
    </dl>
  );
}
