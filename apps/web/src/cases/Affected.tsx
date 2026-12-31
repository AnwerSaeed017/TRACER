import { useEffect, useState } from "react";
import { call, type Node } from "../api";
import { words } from "../format";

/** Where the report format keeps each kind of thing a disruption can be about. */
export const LISTS: Record<string, string> = {
  SUPPLIER: "suppliers",
  SHIPMENT: "shipments",
  PRODUCT: "products",
  CUSTOMER_ORDER: "customer_orders",
  PORT: "ports",
  CARRIER: "carriers",
  WAREHOUSE: "facilities",
  FACTORY: "facilities",
};

/** The code other systems know it by. */
export const codeOf = (node: Node) => node.keys[0]?.split(":").slice(1).join(":") ?? node.label;

/** Finds things by code or name and collects them. */
export function Affected(props: { chosen: Node[]; onChange: (chosen: Node[]) => void }) {
  const { chosen, onChange } = props;
  const [found, setFound] = useState<Node[] | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (query.trim().length < 2) return setFound(null);
    let current = true;
    const timer = setTimeout(async () => {
      const q = encodeURIComponent(query.trim());
      const page = await call<{ items: Node[] }>("GET", `/graph/nodes?q=${q}`).catch(() => null);
      if (current) setFound(page && page.items.filter((n) => n.type in LISTS));
    }, 180);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [query]);
  const without = (node: Node) => chosen.filter((a) => a.id !== node.id);
  const add = (node: Node) => {
    onChange([...without(node), node]);
    setQuery("");
  };

  return (
    <fieldset>
      <legend>What is affected?</legend>
      <div className="finder">
        <input
          aria-label="Code or name"
          placeholder="Code or name, such as SHIP-501"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              if (found?.[0]) add(found[0]);
            }
          }}
        />
      </div>
      {found?.length === 0 && <p className="hint">Nothing has this code or a similar name.</p>}
      <ul className="plain">
        {found?.map((n) => (
          <li key={n.id}>
            <button type="button" className="link" onClick={() => add(n)}>
              Add {n.label}
            </button>{" "}
            <span className="hint">{words(n.type)}</span>
          </li>
        ))}
      </ul>
      <ul className="chosen">
        {chosen.map((n) => (
          <li key={n.id}>
            {n.label}, {words(n.type).toLowerCase()}{" "}
            <button
              type="button"
              className="quiet"
              aria-label={`Remove ${n.label}`}
              onClick={() => onChange(without(n))}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
    </fieldset>
  );
}
