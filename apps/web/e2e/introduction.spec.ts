import { Company, expect, test } from "./companies";

/* Before anybody has an account, and on the first day with an empty company. */

test("a visitor changes the example, and the plan changes with it", async ({ page }) => {
  await page.goto("/"); // nobody has worked here before, so this is where one begins
  await expect(page.getByRole("heading", { name: "A supplier is late. Know what to do next." })).toBeVisible();
  await expect(page.getByRole("heading", { name: "City Hospital and Lakeside Pumps would wait" })).toBeAttached();
  await expect(page.locator("mark")).toHaveText(["PO-1048", "7 days later"]);

  const steps = page.locator(".steps");
  const approve = page.getByRole("button", { name: "Approve this plan" });
  await expect(steps).toContainText("Transfer 60 x ball bearing 6204 from Bremen to Hamburg");
  await page.getByRole("navigation").getByRole("button", { name: "Approve" }).click();
  await approve.click();
  await expect(page.getByText("Here nothing was sent anywhere")).toBeVisible();
  await expect(steps).toContainText("confirmed purchase order");

  await page.getByLabel(/^Safest in the worst case/).check(); // another plan is not approved yet
  await expect(approve).toBeEnabled();
  await expect(steps).toContainText("Buy 130 x ball bearing 6204");

  await page.getByLabel("Bremen may give some of its stock").uncheck();
  await expect(steps).not.toContainText("Bremen to Hamburg");
  await page.getByRole("button", { name: "nothing", exact: true }).click();
  await expect(page.getByText("The plan you chose does not need them")).toBeAttached();
  await page.getByRole("button", { name: "no limit" }).click();
  const late = page.getByRole("slider").first(); // the same as pulling the ship
  await late.focus();
  await late.press("End");
  await expect(page.locator("mark").nth(1)).toHaveText("14 days later");
  await late.press("Home");
  await expect(page.getByRole("heading", { name: "City Hospital would wait" })).toBeAttached();

  await page.getByRole("link", { name: "Odoo 18" }).click(); // needs an account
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
