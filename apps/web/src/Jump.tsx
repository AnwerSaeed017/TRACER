import { useEffect, useId, useState } from "react";
import { call, type CasePage, type Node } from "./api";
import { day, words } from "./format";

type Hit = { href: string; title: string; kind: string };

/** Ctrl K: any case, order, shipment or page by typing part of its name. */
export function Jump({ pages, onClose }: { pages: Hit[]; onClose: () => void }) {
  const [text, setText] = useState("");
  const [found, setFound] = useState<Hit[]>([]);
  const [at, setAt] = useState(0);
  const list = useId();
  const query = text.trim();

  useEffect(() => {
    if (query.length < 2) return setFound([]);
    let current = true;
    const timer = setTimeout(async () => {
      const q = encodeURIComponent(query);
      const [cases, things] = await Promise.all([
        call<CasePage>("GET", `/cases?show=all&limit=6&q=${q}`).catch(() => null),
        call<{ items: Node[] }>("GET", `/graph/nodes?limit=8&q=${q}`).catch(() => null),
      ]);
      if (!current) return;
      setAt(0);
      setFound([
        ...(cases?.items ?? []).map((c) => ({
          href: `#/cases/${c.id}`,
          title: c.summary.split("\n")[0]!,
          kind: `Case, ${day(c.detected_at)}`,
        })),
        ...(things?.items ?? []).map((n) => ({
          href: `#/network/${n.id}`,
          title: n.label,
          kind: words(n.type),
        })),
      ]);
    }, 180);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [query]);

  const hits = [
    ...pages.filter((p) => p.title.toLowerCase().includes(query.toLowerCase())),
    ...(query.length < 2 ? [] : found),
  ];
  const chosen = Math.min(at, hits.length - 1);
  const go = (hit: Hit | undefined) => {
    if (!hit) return;
    location.hash = hit.href;
    onClose();
  };

  return (
    <dialog
      className="jump"
      aria-label="Find anything"
      ref={(element) => {
        if (element && !element.open) element.showModal();
      }}
      onClose={onClose}
      onClick={(event) => event.target === event.currentTarget && onClose()}
    >
      <input
        autoFocus
        role="combobox"
        aria-expanded="true"
        aria-controls={list}
        aria-activedescendant={hits[chosen] ? `${list}-${chosen}` : undefined}
        aria-label="Case, order, shipment, supplier or page"
        placeholder="Case, order, shipment, supplier or page"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
          if (step && hits.length > 0) {
            event.preventDefault();
            setAt((chosen + step + hits.length) % hits.length);
          } else if (event.key === "Enter") {
            event.preventDefault();
            go(hits[chosen]);
          }
        }}
      />
      <ul id={list} role="listbox">
        {hits.map((hit, i) => (
          <li
            key={hit.href}
            id={`${list}-${i}`}
            role="option"
            aria-selected={i === chosen}
            onMouseMove={() => setAt(i)}
            onClick={() => go(hit)}
          >
            {hit.title} <span>{hit.kind}</span>
          </li>
        ))}
      </ul>
      {hits.length === 0 && (
        <p className="hint">{query.length < 2 ? "Type at least two letters." : "Nothing has this in its name."}</p>
      )}
    </dialog>
  );
}
