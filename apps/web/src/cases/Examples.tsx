import { call } from "../api";
import { useAction } from "../useApi";

type Report = { kind: string; summary: string; references: Record<string, string[]>; days: number };

/** What could happen to the demo company, each a different kind of problem. */
const EXAMPLES: [string, Report][] = [
  [
    "Three shipments pass through this port.",
    {
      kind: "port_congestion",
      summary: "Vessels wait about a week at the Port of Karachi",
      references: { ports: ["PORT-KHI"] },
      days: 7,
    },
  ],
  [
    "The main supplier of pumps and valves. It takes other suppliers to help.",
    {
      kind: "supplier_failure",
      summary: "Shenzhen Flow Systems stops all deliveries after a fire",
      references: { suppliers: ["SUP-001"] },
      days: 30,
    },
  ],
  [
    "One shipment. It could be sent faster, for a price.",
    {
      kind: "shipment_delay",
      summary: "SHIP-501 left the factory six days late",
      references: { shipments: ["SHIP-501"] },
      days: 6,
    },
  ],
  [
    "The stock must not be used until it is inspected. Another supplier has a few.",
    {
      kind: "quality_issue",
      summary: "Electric motors M5 failed the inspection",
      references: { products: ["SKU-M5"] },
      days: 14,
    },
  ],
  [
    "Bearings for the fans that are made in Lahore. A customer waits for the fans.",
    {
      kind: "shipment_delay",
      summary: "SHIP-505 is held at the border for twelve days",
      references: { shipments: ["SHIP-505"] },
      days: 12,
    },
  ],
];

export function Examples({ onReported }: { onReported: () => void }) {
  const { busy, error, run } = useAction();
  const report = ({ days, ...what }: Report) =>
    void run(what.summary, async () => {
      const now = Date.now();
      await call(
        "POST",
        "/reports",
        {
          ...what,
          impact_start: new Date(now).toISOString(),
          impact_end: new Date(now + days * 86_400_000).toISOString(),
        },
        { "Idempotency-Key": crypto.randomUUID() },
      );
      onReported();
    });
  return (
    <section className="examples">
      <h2>Let something happen to the demo company</h2>
      {error && <p className="problem">{error}</p>}
      <ul>
        {EXAMPLES.map(([hint, example]) => (
          <li key={example.summary}>
            <button disabled={busy !== null} onClick={() => report(example)}>
              <b>{example.summary}</b>
              <span>{hint}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
