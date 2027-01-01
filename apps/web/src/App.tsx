import { createContext, useContext, useEffect, useState } from "react";
import { session, type CasePage, type Me, type SourceDocument } from "./api";
import { CasesPage } from "./cases/CasesPage";
import { DataPage } from "./data/DataPage";
import { moment, showTimesOf } from "./format";
import { Jump } from "./Jump";
import { LearningPage } from "./LearningPage";
import { NetworkPage } from "./NetworkPage";
import { RulesPage } from "./RulesPage";
import { SignIn } from "./SignIn";
import { SystemPage } from "./SystemPage";
import { isReturning } from "./identity";
import { ConnectPage } from "./tour/ConnectPage";
import { SYSTEMS } from "./tour/systems";
import { TourPage } from "./tour/TourPage";
import { useTheme } from "./theme";
import { useApi } from "./useApi";

const PAGES = {
  cases: ["Cases", CasesPage],
  network: ["Network", NetworkPage],
  learning: ["What worked", LearningPage],
  data: ["Data", DataPage],
  rules: ["Rules", RulesPage],
  system: ["System", SystemPage],
  tour: ["How it works", TourPage],
  connect: ["Connect your systems", ConnectPage],
} as const;
/** Read once or twice: found under the name, by Ctrl K and from where they help, not in the menu. */
const ASIDE: string[] = ["tour", "connect"];

/** The open cases are read once, for the count in the menu and for the pages. */
export type OpenCases = { data: CasePage | undefined; error: string | undefined; reload: () => Promise<void> };
export type PageProps = { id: string | undefined; me: Me; open: OpenCases };

/** Opens a source document from anywhere, with the quoted words marked. */
const OpenDocument = createContext<(id: string, quote?: string) => void>(() => {});
export const useOpenDocument = () => useContext(OpenDocument);

const ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
/** Places with a name of their own; everything else on a page is one thing by its id. */
const PLACES: Partial<Record<keyof typeof PAGES, string[]>> = { cases: ["report"], connect: Object.keys(SYSTEMS) };
const readRoute = () => {
  const [name = "", id = ""] = location.hash.replace(/^#\/?/, "").split("/");
  const page = (name in PAGES ? name : "cases") as keyof typeof PAGES;
  return { page, id: ID.test(id) || PLACES[page]?.includes(id) ? id : undefined };
};

/** Somebody new sees what TRACER is, somebody who has worked here before signs in. */
const KNOWN = "tracer.known";
const firstPage = () =>
  location.hash === "" && !isReturning() && !localStorage.getItem(KNOWN) ? "tour" : readRoute().page;

export function App() {
  const [signedIn, setSignedIn] = useState(session.token() !== null);
  const [page, setPage] = useState(firstPage);
  useEffect(() => {
    const out = () => setSignedIn(false);
    const changed = () => setPage(readRoute().page);
    window.addEventListener("signed-out", out);
    window.addEventListener("hashchange", changed);
    return () => {
      window.removeEventListener("signed-out", out);
      window.removeEventListener("hashchange", changed);
    };
  }, []);
  useEffect(() => {
    if (signedIn) localStorage.setItem(KNOWN, "yes");
  }, [signedIn]);
  if (signedIn) return <Desk />;
  return page === "tour" ? <Visitor /> : <SignIn onDone={() => setSignedIn(true)} />;
}

/** The introduction is open to people without an account. */
function Visitor() {
  useEffect(() => {
    window.document.title = "TRACER";
    window.scrollTo(0, 0);
  }, []);
  return (
    <>
      <header className="top open">
        <a className="brand" href="#/tour">
          <img src="/mark.svg" alt="" width="22" height="22" /> TRACER
        </a>
        <nav />
        <a className="button" href="#/cases">
          Sign in
        </a>
      </header>
      <TourPage />
    </>
  );
}

function Desk() {
  const [route, setRoute] = useState(readRoute);
  const [document, setDocument] = useState<{ id: string; quote?: string } | null>(null);
  const [jumping, setJumping] = useState(false);
  const { theme, toggle } = useTheme();
  const me = useApi<Me>("/me");
  const open = useApi<CasePage>("/cases?show=open&limit=100", 5);
  const waiting = open.data?.items.filter((c) => c.needs).length ?? 0;
  useEffect(() => {
    const changed = () => setRoute(readRoute());
    const pressed = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setJumping(true);
      }
    };
    window.addEventListener("hashchange", changed);
    window.addEventListener("keydown", pressed);
    return () => {
      window.removeEventListener("hashchange", changed);
      window.removeEventListener("keydown", pressed);
    };
  }, []);
  if (me.data) showTimesOf(me.data.time_zone);
  const [title, Page] = PAGES[route.page];
  useEffect(() => {
    window.document.title = `${waiting ? `(${waiting}) ` : ""}${title} | TRACER`;
  }, [title, waiting]);
  useEffect(() => {
    window.scrollTo(0, 0); // in braces: newer browsers return a promise from it
  }, [route.page, route.id]);

  return (
    <OpenDocument value={(id, quote) => setDocument({ id, quote })}>
      <header className="top">
        <a className="brand" href="#/cases">
          <img src="/mark.svg" alt="" width="22" height="22" /> TRACER
        </a>
        <nav aria-label="Main">
          {Object.entries(PAGES).filter(([key]) => !ASIDE.includes(key)).map(([key, [label]]) => (
            <a key={key} href={`#/${key}`} aria-current={key === route.page ? "page" : undefined}>
              {label}
              {key === "cases" && waiting > 0 && (
                <b className="count" title={`${waiting} need attention`}>
                  {waiting}
                </b>
              )}
            </a>
          ))}
        </nav>
        <button className="find" onClick={() => setJumping(true)}>
          Find<span className="roomy"> anything</span> <kbd>Ctrl K</kbd>
        </button>
        <button className="quiet" onClick={toggle}>
          {theme === "day" ? "Dark" : "Light"}
          <span className="roomy"> mode</span>
        </button>
        {me.data && (
          <details
            className="who"
            onClick={(event) => {
              if ((event.target as Element).closest("a")) event.currentTarget.open = false;
            }}
          >
            <summary>{me.data.name}</summary>
            <div>
              <p>
                {me.data.role} at {me.data.tenant}
              </p>
              {ASIDE.map((key) => (
                <a key={key} href={`#/${key}`}>
                  {PAGES[key as keyof typeof PAGES][0]}
                </a>
              ))}
              <button onClick={session.end}>Sign out</button>
            </div>
          </details>
        )}
      </header>
      {jumping && (
        <Jump
          pages={Object.entries(PAGES).map(([key, [label]]) => ({ href: `#/${key}`, title: label, kind: "Page" }))}
          onClose={() => setJumping(false)}
        />
      )}
      {me.error && <p className="problem page">{me.error}</p>}
      {me.data && <Page id={route.id} me={me.data} open={open} />}
      {document && <DocumentView {...document} onClose={() => setDocument(null)} />}
    </OpenDocument>
  );
}

function DocumentView(props: { id: string; quote?: string; onClose: () => void }) {
  const { data, error } = useApi<SourceDocument>(`/documents/${props.id}`);
  const at = props.quote && data ? data.text.indexOf(props.quote) : -1;
  return (
    <dialog
      ref={(element) => {
        if (element && !element.open) element.showModal();
      }}
      onClose={props.onClose}
      onClick={(event) => event.target === event.currentTarget && props.onClose()}
    >
      <form method="dialog">
        <button className="quiet">Close</button>
      </form>
      {error && <p className="problem">{error}</p>}
      {data && (
        <>
          <h2>{data.title}</h2>
          <p className="hint">
            From {data.source} ({data.channel}), received {moment(data.received_at)}
          </p>
          <pre>
            {at < 0 ? (
              data.text
            ) : (
              <>
                {data.text.slice(0, at)}
                <mark>{props.quote}</mark>
                {data.text.slice(at + props.quote!.length)}
              </>
            )}
          </pre>
        </>
      )}
    </dialog>
  );
}
