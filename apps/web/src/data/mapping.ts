import type { Mapping, Table } from "../api";

/** A column is one field, and a field one column or one fixed value. */
export function assign(mapping: Mapping, column: string, field: string): Mapping {
  const columns = Object.fromEntries(
    Object.entries(mapping.columns).filter(([f, c]) => c !== column && f !== field),
  );
  const { [field]: _, ...constants } = mapping.constants;
  return { ...mapping, constants, columns: field ? { ...columns, [field]: column } : columns };
}

export function fix(mapping: Mapping, field: string, value: string): Mapping {
  const { [field]: _, ...others } = mapping.constants;
  return { ...mapping, constants: value.trim() ? { ...others, [field]: value.trim() } : others };
}

/** What this table needs before a line of it can be used. */
export const missing = (table: Table, mapping: Mapping) =>
  table.fields.filter((f) => f.required && !mapping.columns[f.name] && !mapping.constants[f.name]);

/** What is known of a table but not of every entry, and what it would make possible. */
export const couldHave = (table: Table) =>
  table.known === 0
    ? []
    : table.fields.filter((f) => f.known !== null && f.known < table.known && f.gives);

/** The three tables without which nobody can be told who is hit, then the rest as listed. */
export const stillNeeded = (tables: Table[]) => tables.filter((t) => t.needed && t.known === 0);

/** "Bestand 2027.xlsx" says nothing about the system; the last one used does. */
export const sourceOf = (tables: Table[]) => {
  const saved = tables.flatMap((t) => t.mappings);
  saved.sort((a, b) => b.saved_at.localeCompare(a.saved_at));
  return saved[0]?.source_system ?? "erp";
};
