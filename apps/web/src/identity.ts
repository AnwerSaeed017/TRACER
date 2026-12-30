/** Signing in through the company's identity provider (OpenID Connect, code flow with PKCE).
 *  The browser only carries the code; the server exchanges it and checks who it is. */
import { call, session } from "./api";

export type Ways = { providers: { name: string; label: string }[]; demo: boolean };
export type DemoRole = "planner" | "approver" | "admin";

const PENDING = "tracer-sign-in";
type Pending = { provider: string; state: string; nonce: string; verifier: string };

const base64url = (bytes: Uint8Array) =>
  btoa(String.fromCharCode(...bytes))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
const random = () => base64url(crypto.getRandomValues(new Uint8Array(32)));
const here = () => `${location.origin}/`;

export async function leaveForProvider(provider: string): Promise<void> {
  const to = await call<{ endpoint: string; client_id: string; scope: string }>("GET", `/sign-in/${provider}`);
  const pending: Pending = { provider, state: random(), nonce: random(), verifier: random() };
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(pending.verifier));
  sessionStorage.setItem(PENDING, JSON.stringify(pending));
  const url = new URL(to.endpoint);
  for (const [key, value] of Object.entries({
    response_type: "code",
    client_id: to.client_id,
    scope: to.scope,
    redirect_uri: here(),
    state: pending.state,
    nonce: pending.nonce,
    code_challenge: base64url(new Uint8Array(digest)),
    code_challenge_method: "S256",
  }))
    url.searchParams.set(key, value);
  location.assign(url);
}

export const isReturning = () => /[?&](code|error)=/.test(location.search);

/** Back from the provider. The address is cleaned first: a code must not stay in the history. */
export async function returnFromProvider(): Promise<void> {
  const answer = new URLSearchParams(location.search);
  const stored = sessionStorage.getItem(PENDING);
  sessionStorage.removeItem(PENDING);
  history.replaceState(null, "", here() + location.hash);
  const pending = stored ? (JSON.parse(stored) as Pending) : null;
  if (!pending || answer.get("state") !== pending.state)
    throw new Error("This sign-in was not started here, or it took too long. Please sign in again.");
  const code = answer.get("code");
  if (!code) throw new Error("Your company’s sign-in page did not let you in. Please try again.");
  const { token } = await call<{ token: string }>("POST", `/sign-in/${pending.provider}`, {
    code,
    code_verifier: pending.verifier,
    nonce: pending.nonce,
    redirect_uri: here(),
  });
  session.start(token);
}

export async function enterDemo(role: DemoRole): Promise<void> {
  const { token } = await call<{ token: string }>("POST", "/sign-in/demo", { role });
  session.start(token);
}
