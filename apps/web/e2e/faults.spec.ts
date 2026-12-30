import { carriedOut, decision, expect, fault, report, test } from "./companies";

test("the ERP loses an answer and refuses once: nothing happens twice, a person is told", async ({ at }) => {
  const approver = await at("faults").person("approver", "Amir");
  fault("lost_answer", "allocate_inbound");
  await report(approver, "Port congestion", "Karachi port closed", ["PORT-KHI"], 7);
  await decision(approver).getByRole("button", { name: "Approve and carry out" }).click();
  await carriedOut(approver); // it asked the ERP whether it had happened

  fault("refused", "notify_customer");
  await report(approver, "Shipment delay", "SHIP-502 is late again", ["SHIP-502"], 12);
  await decision(approver).getByRole("button", { name: /^Approve/ }).click();
  await expect(decision(approver).getByText(/notify_customer is not possible/).first()).toBeVisible();
});
