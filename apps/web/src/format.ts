import type { Amount } from "./api";

export function money({ amount, currency }: Amount): string {
  const value = Number(amount); // for display only; every calculation happens on the server
  const digits = Number.isInteger(value) ? 0 : 2;
  return `${value.toLocaleString("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits })} ${currency}`;
}

// "Due on the 5th" means the company's 5th, wherever the reader is.
let zone: string | undefined;
export const showTimesOf = (timeZone: string) => void (zone = timeZone);

/** The moment the day of ``at`` begins, in the company's time zone. */
export function startOfDay(at: number): number {
  const there = Date.parse(`${new Date(at).toLocaleString("en-US", { timeZone: zone })} UTC`); // whole seconds
  const ahead = there - Math.floor(at / 1000) * 1000;
  return Math.floor((at + ahead) / 86_400_000) * 86_400_000 - ahead;
}

export const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: zone });

export const moment = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: zone,
  });

/** How long until then, in the unit someone would say it in. */
export function timeLeft(until: string, now = Date.now()): string {
  const hours = Math.floor((Date.parse(until) - now) / 3_600_000);
  if (hours < 0) return "too late";
  if (hours < 1) return "less than an hour left";
  return hours < 48 ? `${count(hours, "hour")} left` : `${count(Math.floor(hours / 24), "day")} left`;
}

export const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "late_share_port" and "PASSES_THROUGH" are keys; people read "Late share port". */
export function words(key: string): string {
  const text = key.split(".").at(-1)!.replaceAll("_", " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "Factory" becomes "Factories". */
export const plural = (word: string) =>
  /[^aeiou]y$/.test(word) ? `${word.slice(0, -1)}ies` : `${word}s`;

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
