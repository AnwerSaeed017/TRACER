import { Company, expect, test } from "./companies";

/* Before anybody has an account, and on the first day with an empty company. */

test("a visitor changes the example, and the plan changes with it", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "See how it works on a late delivery" }).click();
  await expect(page.getByRole("heading", { name: "2 of 3 customers would wait" })).toBeVisible();
  await expect(page.locator("mark")).toHaveText(["PO-1048", "7 days later"]);

  const board = page.locator(".compared");
  const steps = page.locator(".steps");
  await expect(steps).toContainText("Transfer 10 x ball bearing 6204 from Bremen to Hamburg");
  await page.getByRole("button", { name: "Approve this plan" }).click();
  await expect(steps).toContainText("In this example nothing was sent anywhere");

  await board.getByLabel("Safest in the worst case").check(); // another plan is not approved yet
  await expect(page.getByRole("button", { name: "Approve this plan" })).toBeEnabled();
  await expect(steps).toContainText("Buy 180 x ball bearing 6204");

  await page.getByLabel("Bremen may give some of its stock").uncheck();
  await expect(steps).not.toContainText("Bremen to Hamburg");
  await page.getByRole("button", { name: "nothing", exact: true }).click();
  await expect(page.getByText("The plan you chose does not need them")).toBeVisible();
  await page.getByRole("button", { name: "Start over" }).click();
  await page.getByRole("button", { name: "14 days" }).click();
  await expect(page.locator("mark").nth(1)).toHaveText("14 days later");
  await expect(page.locator(".twice")).toContainText("Proposed today");

  await page.getByRole("link", { name: "Connect your ERP" }).click(); // needs an account
  await expect(page.getByText("Use an access token")).toBeVisible();
});

test("an empty company is led from the example to its own data", async ({ browser }) => {
  const company = Company.created("Nordwind Trading", browser);
  const admin = await company.person("admin", "Ada");
  await expect(admin.getByRole("heading", { name: "Nordwind Trading has no data here yet" })).toBeVisible();
  await admin.getByRole("link", { name: "See how it works" }).click();
  await admin.getByRole("link", { name: /^Odoo 18/ }).click();
  await expect(admin.getByRole("heading", { name: "Connect Odoo 18" })).toBeVisible();
  await expect(admin.locator("pre.command")).toContainText("tracer.entrypoints.odoo.app:create_connector");
  await admin.getByRole("button", { name: "Create a token" }).click();
  const token = await admin.locator("code").innerText();

  // What the connector does every 15 minutes, seen on the page without touching it.
  const sent = await admin.request.post("/api/v1/master-data", {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      source_system: "odoo",
      entities: [{ type: "PRODUCT", key: "A1", name: "Ball bearing" }],
      relations: [],
    },
  });
  expect(sent.ok()).toBe(true);
  await expect(admin.getByRole("listitem").filter({ hasText: "Let TRACER read" })).toContainText("done", { timeout: 15_000 });
  await expect(admin.getByRole("row", { name: /Products and components 1/ })).toBeVisible();

  const reader = await company.person("viewer", "Max");
  await reader.getByRole("link", { name: "Connect your systems" }).click();
  await reader.getByRole("link", { name: /^SAP, Dynamics/ }).click();
  await expect(reader.getByText("has to do the first three steps")).toBeVisible();
});
