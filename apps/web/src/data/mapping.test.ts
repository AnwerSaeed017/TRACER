import { expect, test } from "vitest";
import type { Mapping, Table } from "../api";
import { assign, couldHave, fix, missing } from "./mapping";

const mapping: Mapping = {
  columns: { product: "Item", quantity: "Qty" },
  constants: { currency: "PKR" },
  units: {},
  statuses: {},
  decimal: null,
  dates: null,
  repeats: false,
  complete: true,
};
const field = (name: string, required = false, known: number | null = null, gives = "") => ({
  name,
  label: name,
  reads: "code" as const,
  required,
  gives,
  choices: null,
  known,
});
const table: Table = {
  key: "stock",
  label: "Stock",
  gives: "",
  needed: true,
  known: 10,
  as_of: null,
  mappings: [],
  fields: [field("product", true), field("site", true), field("currency"), field("port", false, 4, "what a port hits")],
};

test("a column moves to its new field and leaves the old one", () => {
  expect(assign(mapping, "Item", "site").columns).toEqual({ quantity: "Qty", site: "Item" });
  expect(assign(mapping, "Item", "quantity").columns).toEqual({ quantity: "Item" });
  expect(assign(mapping, "Item", "").columns).toEqual({ quantity: "Qty" });
});

test("a column replaces a fixed value, and an empty value is none", () => {
  expect(assign(mapping, "Curr", "currency").constants).toEqual({});
  expect(fix(mapping, "currency", " ").constants).toEqual({});
  expect(fix(mapping, "site", "1000").constants).toEqual({ currency: "PKR", site: "1000" });
});

test("what is needed, and what more would make possible", () => {
  expect(missing(table, mapping).map((f) => f.name)).toEqual(["site"]);
  expect(missing(table, fix(mapping, "site", "1000"))).toEqual([]);
  expect(couldHave(table).map((f) => f.name)).toEqual(["port"]);
});
