import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

/** A broker is a party paid as a vendor: their bill is a purchase of a service, with tax deducted under 194H. */
export const BROKER: FieldDef["pick"] = {
  endpoint: "/api/core/parties/", permission: "core.view_party", query: { role_assignments__role: "vendor" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};

export const BROKER_SCHEME: FieldDef["ref"] = {
  endpoint: "/api/sales/broker-schemes/", permission: "sales.view_brokerscheme", query: { is_active: "true" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};

export const BROKER_BASIS: [string, string][] = [
  ["", "—"], ["percent", "Percent of the goods' value"], ["per_unit", "An amount for each unit of goods"],
];

/** The broker on an order and their commission as agreed for it: kept on the order, fixed once it is confirmed. */
export const ORDER_BROKER_FIELDS: FieldDef[] = [
  { key: "broker", label: "Broker", kind: "pick", pick: BROKER, show: (row) => String(row.broker_name || "—"),
    hint: "Fixed once the order is confirmed" },
  { key: "broker_scheme", label: "Scheme", kind: "ref", ref: BROKER_SCHEME, hint: "Picked, it writes its basis and rate" },
  { key: "broker_basis", label: "Commission on", kind: "choice", choices: BROKER_BASIS },
  { key: "broker_rate", label: "Commission rate", kind: "decimal", places: 4,
    hint: "A percent of the goods' value, or an amount for each sack (the item's own unit)" },
];

/**
 * The broker's fields as `mayType` (sales.change_brokerscheme, the sales manager's) may write them: a rep picks the
 * scheme, and its basis and rate are read, not typed (the server refuses a typed rate too).
 */
export function orderBrokerFields(mayType: boolean): FieldDef[] {
  return ORDER_BROKER_FIELDS.map((field) =>
    !mayType && (field.key === "broker_basis" || field.key === "broker_rate") ? { ...field, readOnly: true } : field);
}
