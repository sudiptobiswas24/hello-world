import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

export const TENDER_STATUS: Record<string, string> = {
  open: "Being prepared", submitted: "Submitted", won: "Won", lost: "Lost",
};

export const TENDER_TONES: Record<string, string> = { open: "draft", submitted: "open", won: "done", lost: "cancelled" };

/** An account money moves through: the deposit is paid from one and comes back into one. */
export const BANK: FieldDef["ref"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account", query: { holds_money: "true" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};
