import { execFileSync } from "node:child_process";
import { createHmac, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, test as base, type Browser, type Page } from "@playwright/test";
import { COMPANIES } from "./environment.mjs";

type Role = "viewer" | "planner" | "approver" | "admin";
const FILE = new URL(".env", import.meta.url);
export const settings = Object.fromEntries(
  readFileSync(FILE, "utf8")
    .trim()
    .split("\n")
    .map((line) => [line.slice(0, line.indexOf("=")), line.slice(line.indexOf("=") + 2, -1)]),
);

/** Runs a command where the application runs, as the operator of the installation would. */
export const operator = (...command: string[]) =>
  execFileSync(
    "docker",
    ["compose", "--env-file", "apps/web/e2e/.env", "exec", "-T", "api", ...command],
    { cwd: new URL("../../..", import.meta.url), encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
  ).trim();

/** One company with the demo's goods and orders. Its people each have a browser of their own. */
export class Company {
  private readonly tenant: string;
  constructor(
    private readonly name: keyof typeof COMPANIES,
    private readonly browser: Browser,
    tenant = COMPANIES[name]!,
  ) {
    this.tenant = tenant;
  }

  /** A customer who has just signed: nothing is known about them. */
  static created(name: string, browser: Browser): Company {
    const said = operator("tracer", "tenant", "create", "--name", name, "--namespace", "own");
    return new Company("newcomer", browser, /tenant (\S+) created/.exec(said)![1]);
  }

  async person(role: Role, name: string, options: Parameters<Browser["newContext"]>[0] = {}): Promise<Page> {
    const token = operator("tracer", "token", "issue", "--tenant", this.tenant, "--name", name, "--role", role);
    const page = await (await this.browser.newContext(options)).newPage();
    const wrong: string[] = [];
    page.on("pageerror", (error) => wrong.push(String(error)));
    page.on("close", () => expect(wrong).toEqual([]));
    await page.goto("/#/cases");
    await page.getByText("Use an access token").click();
    await page.getByLabel("Access token").fill(token);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page.locator(".who summary")).toHaveText(name);
    return page;
  }

  /** An email as the mail gateway of the company delivers it. */
  async email(subject: string, body: string): Promise<void> {
    const raw = [
      "From: Harbour desk <ops@port.example>",
      "To: disruptions@company.example",
      `Subject: ${subject}`,
      `Date: ${new Date().toUTCString()}`,
      `Message-ID: <${randomUUID()}@port.example>`,
      "",
      body,
    ].join("\r\n");
    const [id, at] = [randomUUID(), Math.floor(Date.now() / 1000)];
    const signature = createHmac("sha256", settings.HOOK_SECRET!).update(`${id}.${at}.${raw}`).digest("hex");
    const response = await fetch(
      `http://127.0.0.1:${settings.PUBLISHED_PORT}/webhooks/mail-${this.name.replace("_", "-")}/emails`,
      {
        method: "POST",
        body: raw,
        headers: {
          "Content-Type": "message/rfc822",
          "X-Tracer-Event-Id": id,
          "X-Tracer-Timestamp": String(at),
          "X-Tracer-Signature": `sha256=${signature}`,
        },
      },
    );
    expect(response.status).toBe(202);
  }
}

/** Makes the simulated ERP misbehave the next time it is asked for this. */
export function fault(kind: string, operation: string, times = 1): void {
  const script =
    "import os,sys,json,urllib.request as u;" +
    "r=u.Request('http://simulator:8100/faults',data=sys.argv[1].encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+json.loads(os.environ['CONNECTORS'])[0]['token']});" +
    "u.urlopen(r)";
  operator("python", "-c", script, JSON.stringify({ fault: kind, operation, times }));
}

export const test = base.extend<{ at: (name: keyof typeof COMPANIES) => Company }>({
  at: async ({ browser }, use) => use((name) => new Company(name, browser)),
});
export { expect };

/** Reports by phone: what happened, to what, for how long. */
export async function report(page: Page, kind: string, what: string, things: string[], days?: number): Promise<void> {
  await page.goto("/#/cases");
  await page.getByRole("button", { name: "Report a disruption" }).click();
  await page.getByLabel("What happened?").fill(what);
  await page.getByLabel("Kind").selectOption({ label: kind });
  if (days) await page.getByLabel(/How many days/).fill(String(days));
  for (const thing of things) {
    await page.getByLabel("Code or name").fill(thing);
    await page.getByRole("button", { name: /^Add / }).first().click();
  }
  await page.getByRole("button", { name: "Report disruption" }).click();
  await open(page, what);
}

export async function open(page: Page, what: string): Promise<void> {
  await page.locator(".risks a", { hasText: what }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(what);
}

/** The panel in which a person decides. */
export const decision = (page: Page) => page.getByLabel("Decision", { exact: true });

/** Every action of the plan has its document number in the ERP, and the case is closed. */
export async function carriedOut(page: Page): Promise<void> {
  await expect(decision(page).getByText(/Closed by/)).toBeVisible();
  const actions = decision(page).locator(".actionlist li");
  await expect(actions).not.toHaveCount(0);
  for (const action of await actions.all()) await expect(action).toContainText(/done \((ERP|WMS) SIM-/);
}
