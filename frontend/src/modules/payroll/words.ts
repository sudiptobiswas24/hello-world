import { quantity } from "../../lib/format";

/** A count of days as a person writes it: "1 day", "1.5 days". "1.00 day(s)" read as a form (hr13). */
export function daysSaid(value: string | number | null | undefined): string {
  const figure = quantity(value === null || value === undefined ? "" : String(value));
  return figure === "1" ? "1 day" : `${figure} days`;
}

/** A clock time to the minute, as punched: "08:05", not "08:05:00" (hr14). */
export function clock(value: unknown): string {
  return typeof value === "string" ? value.slice(0, 5) : "";
}
