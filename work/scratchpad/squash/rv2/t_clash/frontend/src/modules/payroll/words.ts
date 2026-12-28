import { date, money, quantity } from "../../lib/format";

/** A count of days as a person writes it: "1 day", "1.5 days". "1.00 day(s)" read as a form (hr13). */
export function daysSaid(value: string | number | null | undefined): string {
  const figure = quantity(value === null || value === undefined ? "" : String(value));
  return figure === "1" ? "1 day" : `${figure} days`;
}

/** A clock time to the minute, as punched: "08:05", not "08:05:00" (hr14). */
export function clock(value: unknown): string {
  return typeof value === "string" ? value.slice(0, 5) : "";
}

/** A count with its noun as a person writes it: "1 row", "2 rows". "row(s)" read as a form (hr13). */
export function counted(value: number, noun: string, nouns = `${noun}s`): string {
  return `${value} ${value === 1 ? noun : nouns}`;
}

/**
 * An advance as the clerk knows it, in the app's own forms: "Salary advance of 5,000.00 from 01 Dec 2026". The
 * worksheet read "..., recovered from 01-12-2026: recovered" (hr12).
 */
export function advanceSaid(row: Record<string, unknown>): string {
  return `${String(row.kind ?? "")} of ${money(row.given as string)} from ${date(row.recover_from as string)}`;
}
