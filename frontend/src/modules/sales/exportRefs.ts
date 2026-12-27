import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

/** A customs shipping bill, by its number, date and port: what a refund claim's line names. */
export const SHIPPING_BILL: FieldDef["pick"] = {
  endpoint: "/api/sales/shipping-bills/", permission: "sales.view_shippingbill",
  label: (row: Row) => `${String(row.sb_number)} · ${String(row.port_code)} · ${String(row.invoice_number)}`,
  detail: (row: Row) => `${String(row.sb_date)} · ${String(row.customer_name)}`,
};

/** An account money comes into: where customs paid the refund. */
export const MONEY_IN: FieldDef["ref"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account", query: { holds_money: "true" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};

/** Where what customs rejected of a refund is charged: an expense account, the loss. */
export const CHARGED_TO: FieldDef["ref"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account",
  query: { account_type: "expense", is_active: "true" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};

export const CLAIM_STATUS: Record<string, string> = { draft: "Draft", lodged: "Lodged", void: "Void" };
export const CLAIM_TONES: Record<string, string> = { draft: "draft", lodged: "open", void: "void" };
