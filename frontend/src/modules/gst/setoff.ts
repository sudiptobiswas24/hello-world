/** The set-off's working (apps/gst/setoff.py) as rows by head: what was owed, what paid it, what is left. */
export type HeadMoney = Record<string, string>;
export type Working = {
  period: string; date: string; due_date: string; days_late: number; filed: boolean;
  opening: HeadMoney; added: HeadMoney; liability: HeadMoney; credit: HeadMoney;
  // What a 4(C) below nil takes back beyond the month's credit: tax payable, paid as output tax is. Not kept by a
  // set-off made before it was worked out (none could take any back then).
  taken_back?: HeadMoney;
  used: Record<string, HeadMoney>; cash: HeadMoney; closing: HeadMoney; interest: HeadMoney; late_fee: HeadMoney;
};
export type HeadRow = Record<string, unknown> & { id: string };

export const HEADS = ["igst", "cgst", "sgst", "cess"] as const;

export function headRows(working: Working): HeadRow[] {
  return HEADS.map((head) => ({
    id: head,
    head: head.toUpperCase(),
    liability: working.liability[head],
    opening: working.opening[head],
    added: working.added[head],
    taken_back: working.taken_back?.[head] ?? "0",
    by_igst: working.used.igst?.[head] ?? "0",
    by_cgst: working.used.cgst?.[head] ?? "0",
    by_sgst: working.used.sgst?.[head] ?? "0",
    by_cess: working.used.cess?.[head] ?? "0",
    cash: working.cash[head],
    interest: working.interest[head],
    late_fee: working.late_fee[head] ?? "0",
    closing: working.closing[head],
  }));
}

export const HEAD_COLUMNS = [
  { key: "head", label: "Head", width: "5rem" },
  { key: "liability", label: "Output tax", kind: "money" as const, width: "9rem" },
  { key: "opening", label: "Credit brought", kind: "money" as const, width: "9rem" },
  { key: "added", label: "Credit of the month, 4(C)", kind: "money" as const, width: "9rem" },
  { key: "taken_back", label: "4(C) below nil, payable", kind: "money" as const, width: "9rem" },
  { key: "by_igst", label: "Paid by IGST", kind: "money" as const, width: "9rem" },
  { key: "by_cgst", label: "Paid by CGST", kind: "money" as const, width: "9rem" },
  { key: "by_sgst", label: "Paid by SGST", kind: "money" as const, width: "9rem" },
  { key: "by_cess", label: "Paid by cess", kind: "money" as const, width: "8rem" },
  { key: "cash", label: "Cash", kind: "money" as const, width: "9rem" },
  { key: "interest", label: "Interest", kind: "money" as const, width: "8rem" },
  { key: "late_fee", label: "Late fee", kind: "money" as const, width: "8rem" },
  { key: "closing", label: "Credit left", kind: "money" as const, width: "9rem" },
];
