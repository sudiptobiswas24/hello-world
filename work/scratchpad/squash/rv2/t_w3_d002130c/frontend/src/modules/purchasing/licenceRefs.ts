import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

export const LICENCE_KINDS: [string, string][] = [["advance", "Advance Authorisation"], ["epcg", "EPCG"]];
export const LICENCE_KIND: Record<string, string> = Object.fromEntries(LICENCE_KINDS);
export const LICENCE_STATUS: Record<string, string> = { open: "Open", redeemed: "Redeemed" };

export const UNIT: FieldDef["ref"] = {
  endpoint: "/api/core/units-of-measure/", permission: "core.view_unitofmeasure", label: (row: Row) => String(row.code),
};

/** An open licence, for a bill of entry clearing goods under it. */
export const OPEN_LICENCE: FieldDef["ref"] = {
  endpoint: "/api/purchasing/licences/", permission: "purchasing.view_licence", query: { status: "open" },
  label: (row: Row) => `${LICENCE_KIND[String(row.kind)] ?? ""} ${String(row.number)}`,
};
