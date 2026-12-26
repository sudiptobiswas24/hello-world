/** The financial years an annual return may be asked for: the last six ended, newest first, as "2025-26". */
export function endedYears(today: string): [string, string][] {
  const [year, month] = today.split("-").map(Number) as [number, number];
  // A year ends on 31 March: in April 2026 the newest ended is 2025-26.
  const newest = month >= 4 ? year - 1 : year - 2;
  return Array.from({ length: 6 }, (_, i) => newest - i).map((first) => {
    const label = `${first}-${String(first + 1).slice(2)}`;
    return [label, label];
  });
}
