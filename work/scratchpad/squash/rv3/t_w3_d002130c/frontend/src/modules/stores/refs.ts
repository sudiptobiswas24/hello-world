import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

export const WAREHOUSE: FieldDef["ref"] = {
  endpoint: "/api/inventory/warehouses/", permission: "inventory.view_warehouse",
  label: (row: Row) => String(row.name || row.code),
};
export const ITEM: FieldDef["pick"] = {
  endpoint: "/api/inventory/items/", permission: "inventory.view_item",
  label: (row: Row) => `${String(row.sku)} · ${String(row.name)}`,
};
export const LOT: FieldDef["pick"] = {
  endpoint: "/api/inventory/lots/", permission: "inventory.view_lot",
  label: (row: Row) => `${String(row.code)} · ${String(row.item_label ?? "")}`,
};
export const BIN: FieldDef["ref"] = {
  endpoint: "/api/inventory/bins/", permission: "inventory.view_storagebin",
  label: (row: Row) => `${String(row.code)} · ${String(row.warehouse_name ?? "")}`,
};
export const REASON: FieldDef["ref"] = {
  endpoint: "/api/inventory/adjustment-reasons/", permission: "inventory.view_adjustmentreason",
  label: (row: Row) => String(row.name),
};
// A department's indent and the issue that fills it (O735).
const coded = (row: Row) => `${String(row.code)} · ${String(row.name)}`;
export const DEPARTMENT: FieldDef["ref"] = {
  endpoint: "/api/hr/departments/", permission: "hr.view_department", label: coded,
};
export const COST_CENTRE: FieldDef["ref"] = {
  endpoint: "/api/accounting/cost-centres/", permission: "accounting.view_costcentre", query: { is_active: "true" },
  label: coded,
};
/** What the consumption is: an expense account. The server refuses the rest. */
export const EXPENSE_ACCOUNT: FieldDef["pick"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account",
  query: { account_type: "expense", is_active: "true" }, label: coded,
};
export const EMPLOYEE: FieldDef["pick"] = {
  endpoint: "/api/hr/employees/", permission: "hr.view_employee",
  label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}`,
};
