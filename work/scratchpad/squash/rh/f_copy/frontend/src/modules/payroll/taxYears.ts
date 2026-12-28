/**
 * The tax years a salary-tax screen offers, newest first: from the first the system worked salary tax for (2026-27)
 * to the one today is in, which starts in April. Each is [the year it starts, "2026-27"].
 */
const today = new Date();
const latest = today.getMonth() >= 3 ? today.getFullYear() : today.getFullYear() - 1;
export const TAX_YEARS: [string, string][] = Array.from({ length: Math.max(1, latest - 2025) }, (_, n) => 2026 + n)
  .reverse().map((year) => [String(year), `${year}-${String((year + 1) % 100).padStart(2, "0")}`]);
