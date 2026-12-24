import { dateTime } from "../../lib/format";

type Row = Record<string, unknown>;

/**
 * What a count's freeze reads. frozen_at is kept once the count posts, as the record of when the hold began; the
 * hold itself ends with the post. Read as "Frozen since" on a posted count it said the warehouse was still held
 * while transfers moved stock out of it (the 24 December drive, inv11).
 */
export function freezeText(row: Row): string {
  if (!row.frozen_at) return "Not frozen";
  const since = dateTime(row.frozen_at as string);
  if (!row.posted) return `Since ${since}`;
  return row.posted_at ? `From ${since} until it posted, ${dateTime(row.posted_at as string)}` : `From ${since} until it posted`;
}
