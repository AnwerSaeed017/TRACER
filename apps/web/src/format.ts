import type { Amount } from "./api";

export function money({ amount, currency }: Amount): string {
  const value = Number(amount); // for display only; every calculation happens on the server
  const digits = Number.isInteger(value) ? 0 : 2;
  return `${value.toLocaleString("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits })} ${currency}`;
}

export const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });

export const moment = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

export const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "late_share_port" and "PASSES_THROUGH" are keys; people read "Late share port". */
export function words(key: string): string {
  const text = key.split(".").at(-1)!.replaceAll("_", " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const STRATEGIES: Record<string, string> = {
  balanced: "Lowest expected cost",
  cautious: "Safest in the worst case",
  no_spend: "Move only what we have",
  do_nothing: "Do nothing",
};
export const strategy = (key: string) => STRATEGIES[key] ?? words(key);

/** A stored value as text: {"amount": "5", "unit": "EACH"} becomes "5 each". */
export function value(v: unknown): string {
  if (v !== null && typeof v === "object" && "amount" in v) {
    const { amount, currency, unit } = v as { amount: string; currency?: string; unit?: string };
    return currency ? money({ amount, currency }) : `${amount} ${(unit ?? "").toLowerCase()}`.trim();
  }
  if (typeof v === "string" && /^\d{4}-\d\d-\d\dT/.test(v)) return moment(v);
  if (typeof v === "string" && /^[a-z]+(_[a-z]+)*$/.test(v)) return words(v); // a status, not a name
  return typeof v === "string" ? v : JSON.stringify(v);
}
