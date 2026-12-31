import type { Analysis, Hypothesis } from "../api";
import { useOpenDocument } from "../App";
import { day, moment } from "../format";

export function Why({ analysis }: { analysis: Analysis }) {
  const openDocument = useOpenDocument();
  const { diagnosis, evidence, similar } = analysis;
  if (!diagnosis) return null;
  const [first, ...others] = diagnosis.hypotheses;
  const known = diagnosis.verdict === "supported";
  return (
    <>
      <section>
        <h2>Why it happened</h2>
        {known && first ? (
          <>
            <p className="cause">
              {first.label}, <span>{first.strength} support</span>
            </p>
            <Seen hypothesis={first} onOpen={openDocument} />
            {others.length > 0 && (
              <p className="hint">
                Less likely: {others.map((h) => `${h.label.toLowerCase()} (${h.strength})`).join(", ")}.
              </p>
            )}
          </>
        ) : (
          <>
            <p className="cause">Not established</p>
            {diagnosis.next_question && <p>To find out: {diagnosis.next_question}</p>}
            {first && <Seen hypothesis={first} onOpen={openDocument} />}
          </>
        )}
        <p className="hint">
          Signals were read by {diagnosis.read_by === "model" ? "a language model" : "keywords"}; the
          causes are weighed by fixed rules.
        </p>
      </section>
      {evidence && evidence.length > 0 && (
        <section>
          <h2>What was read</h2>
          <ul className="plain">
            {[...new Map(evidence.map((e) => [e.document_id, e])).values()].map((e) => (
              <li key={e.document_id}>
                <button className="link" onClick={() => openDocument(e.document_id)}>
                  {e.title}
                </button>{" "}
                <span className="hint">
                  {e.source}, {moment(e.received_at)}
                </span>
              </li>
            ))}
          </ul>
          {[...new Map(evidence.flatMap((e) => (e.withheld ?? []).map((text) => [text, e.title])))].map(
            ([text, title]) => (
              <p className="problem" key={text}>
                “{title}” contains text addressed to this software. It was not used: “{text}”
              </p>
            ),
          )}
        </section>
      )}
      {similar && similar.length > 0 && (
        <section>
          <h2>What happened last time</h2>
          <ul className="plain">
            {similar.map((s) => (
              <li key={s.case_id}>
                <a href={`#/cases/${s.case_id}`}>{day(s.happened_at)}</a>: {s.summary}{" "}
                <span className="hint">Compared because: {s.because.join(", ")}.</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

const GRAPH = "knowledge-graph";

/** One sentence can say two things; it is quoted once. */
const once = (seen: Hypothesis["supported_by"]) => [
  ...new Map(seen.map((s) => [`${s.evidence_id} ${s.quote}`, s])).values(),
];

function Seen(props: { hypothesis: Hypothesis; onOpen: (id: string, quote: string) => void }) {
  const { supported_by, weakened_by } = props.hypothesis;
  const line = (sign: string, s: Hypothesis["supported_by"][number]) => (
    <li key={sign + s.signal + s.evidence_id}>
      {sign}{" "}
      {s.evidence_id === GRAPH ? (
        s.quote
      ) : (
        <button className="link" onClick={() => props.onOpen(s.evidence_id, s.quote)}>
          “{s.quote}”
        </button>
      )}
    </li>
  );
  return (
    <ul className="plain">
      {once(supported_by).map((s) => line("For:", s))}
      {once(weakened_by).map((s) => line("Against:", s))}
    </ul>
  );
}
