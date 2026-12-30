import { createContext, useContext, useEffect, useState, type FormEvent } from "react";
import { call, session, type Me, type SourceDocument } from "./api";
import { CasesPage } from "./cases/CasesPage";
import { moment } from "./format";
import { LearningPage } from "./LearningPage";
import { NetworkPage } from "./NetworkPage";
import { RulesPage } from "./RulesPage";
import { SystemPage } from "./SystemPage";
import { useAction, useApi } from "./useApi";

const PAGES = {
  cases: ["Cases", CasesPage],
  network: ["Network", NetworkPage],
  learning: ["What worked", LearningPage],
  rules: ["Rules", RulesPage],
  system: ["System", SystemPage],
} as const;

type PageProps = { id: string | undefined; me: Me };
export type { PageProps };

/** Opens a source document from anywhere, with the quoted words marked. */
const OpenDocument = createContext<(id: string, quote?: string) => void>(() => {});
export const useOpenDocument = () => useContext(OpenDocument);

const readRoute = () => {
  const [page = "", id] = location.hash.replace(/^#\/?/, "").split("/");
  return { page: (page in PAGES ? page : "cases") as keyof typeof PAGES, id: id || undefined };
};

export function App() {
  const [signedIn, setSignedIn] = useState(session.token() !== null);
  useEffect(() => {
    const out = () => setSignedIn(false);
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  return signedIn ? <Desk /> : <SignIn onDone={() => setSignedIn(true)} />;
}

function Desk() {
  const [route, setRoute] = useState(readRoute);
  const [document, setDocument] = useState<{ id: string; quote?: string } | null>(null);
  const me = useApi<Me>("/me");
  useEffect(() => {
    const changed = () => setRoute(readRoute());
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  const [title, Page] = PAGES[route.page];
  useEffect(() => void (window.document.title = `${title} | TRACER`), [title]);

  return (
    <OpenDocument value={(id, quote) => setDocument({ id, quote })}>
      <header className="top">
        <a className="brand" href="#/cases">
          <img src="/mark.svg" alt="" width="22" height="22" /> TRACER
        </a>
        <nav aria-label="Main">
          {Object.entries(PAGES).map(([key, [label]]) => (
            <a key={key} href={`#/${key}`} aria-current={key === route.page ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
        {me.data && (
          <span className="who">
            {me.data.name}, {me.data.role} at {me.data.tenant}
          </span>
        )}
        <button className="quiet" onClick={session.end}>
          Sign out
        </button>
      </header>
      {me.error && <p className="problem page">{me.error}</p>}
      {me.data && <Page id={route.id} me={me.data} />}
      {document && <DocumentView {...document} onClose={() => setDocument(null)} />}
    </OpenDocument>
  );
}

function SignIn({ onDone }: { onDone: () => void }) {
  const { busy, error, run } = useAction();
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const token = String(new FormData(event.currentTarget).get("token")).trim();
    void run("sign in", async () => {
      session.start(token);
      try {
        await call<Me>("GET", "/me");
      } catch (problem) {
        sessionStorage.clear();
        throw problem;
      }
      onDone();
    });
  };
  return (
    <main className="signin">
      <form onSubmit={submit}>
        <h1>TRACER</h1>
        <p>See what a disruption will do to your orders, and decide what to do about it.</p>
        <label>
          Access token
          <input name="token" type="password" autoComplete="current-password" required autoFocus />
        </label>
        <button className="primary" disabled={busy !== null}>
          Sign in
        </button>
        {error && (
          <p className="problem" role="alert">
            {error === "authentication failed"
              ? "This token is not valid, or it has expired. Ask your administrator for a new one."
              : error}
          </p>
        )}
        <p className="hint">Your administrator issues tokens. Closing this tab signs you out.</p>
      </form>
    </main>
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
