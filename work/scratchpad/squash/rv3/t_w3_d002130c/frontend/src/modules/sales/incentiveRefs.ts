import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

export const SCHEMES: [string, string][] = [["rodtep", "RoDTEP"], ["drawback", "Duty drawback"]];
export const SCHEME: Record<string, string> = Object.fromEntries(SCHEMES);

export const INCENTIVE_STATUS: Record<string, string> = { open: "Outstanding", cleared: "Cleared", void: "Void" };
export const INCENTIVE_TONES: Record<string, string> = { open: "open", cleared: "done", void: "void" };

export const SCRIP_STATUS: Record<string, string> = { draft: "Draft", credited: "Credited", void: "Void" };
export const SCRIP_TONES: Record<string, string> = { draft: "draft", credited: "open", void: "void" };

export const USE_KIND: Record<string, string> = { sold: "Sold", lapsed: "Lapsed", duty: "Paid duty" };

/** RoDTEP booked on a shipping bill and still outstanding: what a scrip's line credits. */
export const RODTEP_DUE: FieldDef["pick"] = {
  endpoint: "/api/sales/export-incentives/", permission: "sales.view_exportincentive",
  query: { scheme: "rodtep", voided_on__isnull: "true" },
  label: (row: Row) => `SB ${String(row.sb_number)} · ${String(row.invoice_number)} · ${String(row.outstanding)} outstanding`,
  detail: (row: Row) => `${String(row.sb_date)} · ${String(row.customer_name)}`,
};
