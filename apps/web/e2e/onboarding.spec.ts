import type { Page } from "@playwright/test";
import { Company, decision, expect, report, settings, test } from "./companies";

/* Two invented companies on their first day: nothing is prepared, everything they bring is a file
 * from their own system, in their own language and way of writing. */

const from = (days: number) => new Date(Date.now() + days * 86_400_000);
const parts = (at: Date) => [String(at.getUTCDate()).padStart(2, "0"), at.getUTCMonth(), at.getUTCFullYear()] as const;
const lahore = (days: number) => {
  const [d, m, y] = parts(from(days));
  return `${d}-${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m]}-${String(y).slice(2)}`;
};
const bochum = (days: number) => {
  const [d, m, y] = parts(from(days));
  return `${d}.${String(m + 1).padStart(2, "0")}.${y}`;
};

const PAKISTAN: Record<string, string> = {
  products: "Item Code,Item Name,UOM\n100-210,Water pump 2 HP,Nos",
  sites: 'Godown Code,Godown,Freight per Unit,Transit Days\n1000,Lahore,,\n2000,Karachi,"1,260.00",2',
  suppliers: "Vendor Code,Vendor Name\n70011,Shenzhen Hydro Co\n70025,Gujranwala Motors",
  stock:
    "Item Code,Godown,Closing Balance,UOM,Reorder Level\n100-210,1000,30,Nos,0\n100-210,2000,60,Nos,10",
  purchase_orders:
    "PO No.,Vendor Code,Item Code,Order Qty,UOM,Expected Date,Godown,Status\n" +
    `4500012345,70011,100-210,200,Nos,${lahore(4)},1000,In Transit`,
  sales_orders:
    "SO No.,Party Code,Party Name,Item Code,Order Qty,UOM,Delivery Date,Godown,Late Penalty/Day\n" +
    `80001,9001,Shalimar Hospital,100-210,150,Nos,${lahore(8)},1000,"4,20,000.00"`,
  supplier_prices:
    "Vendor Code,Item Code,Rate,Lead Time (Days),Available Qty,Min Order Qty\n" +
    '70025,100-210,"36,960.00",3,500,20',
};

async function setUp(admin: Page, currency: string, zone: string): Promise<void> {
  await admin.getByRole("link", { name: "Connect your systems" }).click();
  await admin.getByRole("link", { name: /^SAP, Dynamics/ }).click();
  await admin.getByRole("link", { name: "Open the rules" }).click();
  await admin.getByLabel("Currency of all amounts").fill(currency);
  await admin.getByLabel(/Time zone/).fill(zone);
  // Amounts of another currency are never taken over: each one is stated again.
  await admin.getByLabel(/An approver may approve/).fill("9000000");
  await admin.getByLabel(/Two people must approve/).fill("9000000");
  await admin.getByLabel(/A late day costs/).fill("5000");
  await admin.getByRole("button", { name: "Save as version 1" }).click();
  await expect(admin.getByRole("button", { name: "Save as version 2" })).toBeVisible();
  await admin.getByRole("link", { name: "Data", exact: true }).click();
}

const bring = (admin: Page, name: string, text: string) =>
  admin.locator("input[type=file]").setInputFiles({ name, mimeType: "text/csv", buffer: Buffer.from(text) });

test("Lahore: seven lists from the accounting system, and the first plan", async ({ browser }) => {
  const company = Company.created("Ravi Pumps & Fittings", browser);
  const admin = await company.person("admin", "Amal");
  await setUp(admin, "PKR", "Asia/Karachi");

  for (const [table, text] of Object.entries(PAKISTAN)) {
    await bring(admin, `${table}.csv`, text);
    await expect(admin.getByRole("heading", { name: /can be used$/ })).toHaveText(/^(All|The line)/); // nothing to correct
    await admin.getByRole("button", { name: /^Import \d+ line/ }).click();
    await expect(admin.getByRole("status").first()).toBeVisible();
  }
  await expect(admin.getByRole("heading", { level: 1 })).toHaveText("The tables that matter most are here");

  await report(admin, "Shipment delay", "Shenzhen loaded the pumps late", ["4500012345"], 10);
  await expect(admin.getByText(/If nobody acts, 1 of 1 order is late/)).toBeVisible();
  await expect(decision(admin)).toContainText("Transfer 50 x Water pump 2 HP from Karachi");
  await expect(decision(admin)).toContainText("Buy 70 x Water pump 2 HP from Gujranwala Motors");
  await expect(decision(admin)).toContainText("PKR");
  await decision(admin).getByRole("button", { name: "Approve", exact: true }).click();
  await decision(admin).getByRole("button", { name: "Everything is done" }).click();
  await expect(decision(admin).getByText(/Closed by/)).toBeVisible();
});

test("Bochum: a column nobody could guess, then a job that sends the list every night", async ({ browser }) => {
  const company = Company.created("Pumpenwerk Bochum", browser);
  const admin = await company.person("admin", "Jo");
  await setUp(admin, "EUR", "Europe/Berlin");

  const list = (...lines: string[]) => ["Material;Werk;ZZ_F07;ME", ...lines].join("\n");
  await bring(admin, "lager.csv", list("100-210;1000;1.250;ST", "100-355;1000;30,5;KG"));
  await admin.getByLabel("ZZ_F07 is").selectOption({ label: "Quantity in stock (needed)" });
  await expect(admin.getByRole("heading", { name: "All 2 lines can be used" })).toBeVisible();
  await expect(admin.getByRole("cell", { name: "1250", exact: true })).toBeVisible(); // not 1.25
  await admin.getByRole("button", { name: "Import 2 lines" }).click();

  await admin.getByLabel("Name of the program").fill("Nightly SAP export");
  await admin.getByRole("button", { name: "Create a token" }).click();
  const token = await admin.locator("code").innerText();
  const [, path] = /(\/api\/v1\/tables\/\S+)/.exec(await admin.locator("pre.command").innerText())!;
  const send = (body: string) =>
    fetch(`http://127.0.0.1:${settings.PUBLISHED_PORT}${path}`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body,
    });
  const night = await send(list("100-210;1000;1.100;ST", "100-355;1000;30,5;KG"));
  expect(night.status).toBe(200);
  expect((await night.json()).report).toMatchObject({ created: 0, updated: 1, problems: [] });
  expect((await send("Something;else\n1;2")).status).toBe(422);

  // The job may bring data in and nothing else.
  const rule = await fetch(`http://127.0.0.1:${settings.PUBLISHED_PORT}/api/v1/policy`, {
    method: "PATCH",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: "{}",
  });
  expect(rule.status).toBe(403);
  await admin.getByRole("button", { name: "End access" }).click();
  await expect(admin.getByRole("button", { name: "End access" })).toHaveCount(0);
  expect((await send(list("100-210;1000;9;ST"))).status).toBe(401);
});
