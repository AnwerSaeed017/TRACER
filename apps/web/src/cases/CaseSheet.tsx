import { useRef, useState } from "react";
import type { Case, Me } from "../api";
import { useOpenDocument } from "../App";
import { count, money, moment, words } from "../format";
import { useApi } from "../useApi";
import { Decision } from "./Decision";
import { Options } from "./Options";
import { headline } from "./needs";
import { Waiting } from "./Overview";
import { Record } from "./Record";
import { SupplyPath } from "./SupplyPath";
import { TimeBoard } from "./TimeBoard";
import { Track } from "./Track";
import { Why } from "./Why";

export function CaseSheet({ id, me, onDecided }: { id: string; me: Me; onDecided: () => void }) {
  const acted = useRef(0); // what somebody just decided shows within seconds
  const { data, error, set } = useApi<Case>(`/cases/${id}`, (c) =>
    (c.run === "waiting" || c.run === "done") && Date.now() - acted.current > 20_000 ? 10 : 2,
  );
  // The option whose consequences the time board shows; the proposed one unless chosen.
  const [preview, setPreview] = useState<string | null>(null);
  if (!data)
    return (
      <main className="sheet">{error ? <p className="problem">{error}</p> : <Waiting rows={5} />}</main>
    );

  const { situation, impact, options, proposal } = data.analysis;
  const shown =
    options?.items.find((o) => o.strategy === (preview ?? proposal?.strategy)) ?? proposal ?? null;
  const decided = (next: Case) => {
    acted.current = Date.now();
    set(next);
    setPreview(null);
    onDecided();
  };

  return (
    <>
      <main className="sheet">
        <Track data={data} />
        <h1>{headline(data)}</h1>
        <p className="lead">
          {words(data.kind)}, reported {moment(data.detected_at)}.{" "}
          {impact ? (
            impact.unclear ? (
              "It is not known yet what this affects, so it may still make orders late."
            ) : impact.late_orders === 0 ? (
              Number(impact.expected_total.amount) > 0 ? (
                <>
                  As estimated, no order becomes late. It could last longer; if nobody acts, the expected cost is{" "}
                  <b>{money(impact.expected_total)}</b>.
                </>
              ) : (
                "No order becomes late because of it."
              )
            ) : (
              <>
                If nobody acts,{" "}
                <b>
                  {impact.late_orders} of {count(impact.orders.length, "order")}
                </b>{" "}
                {impact.late_orders === 1 ? "is" : "are"} late, at an expected cost of{" "}
                <b>{money(impact.expected_total)}</b>.
              </>
            )
          ) : (
            "Working out what it affects."
          )}
        </p>
        {error && <p className="problem">{error}</p>}

        {options && !impact?.unclear && (
          <Options
            data={data}
            me={me}
            shown={shown?.strategy ?? null}
            onShow={setPreview}
            onChanged={decided}
          />
        )}
        {situation && impact && (impact.orders.length > 0 || situation.shipments.length > 0) && (
          <TimeBoard shipments={situation.shipments} impact={impact} plan={shown} />
        )}
        {situation && <Notes {...situation} />}
        <SupplyPath analysis={data.analysis} option={shown} />
        {data.analysis.explanation && <Explanation {...data.analysis.explanation} />}
        <Why analysis={data.analysis} />
        <Record data={data} />
      </main>
      <Decision data={data} me={me} onChanged={decided} />
    </>
  );
}

function Notes(props: { assumptions: string[]; gaps: string[]; stock_on_hold: string[] }) {
  const notes = [
    ...props.gaps.map((g) => `Missing: ${g}`),
    ...props.assumptions.map((a) => `Assumed: ${a}`),
    ...props.stock_on_hold.map((s) => `On hold: ${s}`),
  ];
  if (notes.length === 0) return null;
  return (
    <ul className="notes" aria-label="What this is based on">
      {notes.map((n) => (
        <li key={n}>{n}</li>
      ))}
    </ul>
  );
}

function Explanation(props: NonNullable<Case["analysis"]["explanation"]>) {
  const openDocument = useOpenDocument();
  // The text cites facts as [F1] and passages of source documents as [P1].
  const cited = (text: string) =>
    text.split(/(\[[A-Z]\d+\])/).map((part, i) => {
      const source = props.sources[part.slice(1, -1)];
      if (!source) return part.replace(/^\[[A-Z]\d+\]$/, "");
      const cite = <abbr title={source.text}>{part.slice(1, -1)}</abbr>;
      return source.untrusted ? (
        <button key={i} className="cite" onClick={() => openDocument(source.source)}>
          {cite}
        </button>
      ) : (
        <span key={i} className="cite">
          {cite}
        </span>
      );
    });
  return (
    <section>
      <h2>In short</h2>
      {props.written_by === "model" ? (
        <p className="prose">{cited(props.text)}</p>
      ) : (
        <ul className="facts-list">
          {(props.text.match(/.+?(?:\s*\[[A-Z]\d+\])+|.+$/gs) ?? []).map((fact, i) => (
            <li key={i}>{cited(fact.trim())}</li>
          ))}
        </ul>
      )}
      <p className="hint">
        {props.written_by === "model"
          ? "Written by a language model from the facts above. Every number was checked against them."
          : "Put together from the facts above, without a language model."}
        {props.rejected_because && ` A model's text was discarded: ${props.rejected_because}.`}
      </p>
    </section>
  );
}
