import { defineConfig } from "@playwright/test";

/* The scenarios of a customer's day, in a real browser against a running installation:
 *   node e2e/environment.mjs
 *   docker compose --env-file apps/web/e2e/.env --profile demo up --build --detach --wait api worker simulator keycloak
 *   npm --prefix apps/web run e2e
 */
export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/setup.ts",
  timeout: 60_000,
  expect: { timeout: 20_000 }, // a plan is calculated while the page waits
  workers: 4,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:8001",
    channel: "chrome",
    launchOptions: { args: ["--host-resolver-rules=MAP keycloak 127.0.0.1"] },
    viewport: { width: 1440, height: 900 },
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "days", testIgnore: "faults.spec.ts" },
    // The simulated ERP misbehaves for everybody, so nobody else may be using it.
    { name: "faults", testMatch: "faults.spec.ts", dependencies: ["days"] },
  ],
});
