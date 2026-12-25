import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const CHARGE: FieldDef["ref"] = { endpoint: "/api/accounting/charge-types/", permission: "accounting.view_chargetype", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/** Which charge is freight, and where the sales side's own money lands. Each posting keeps what it read. */
export default function SalesSettingsForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/sales-settings/"
      back="/sales/sales-settings"
      backLabel="Sales settings"
      newTitle="New sales settings"
      heading={() => "Sales settings"}
      permissions={{ change: "sales.change_salessettings" }}
      fields={[
        { key: "freight_charge", label: "Freight charge", kind: "ref", ref: CHARGE, hint: "A line of it is freight: billed only on paid terms, and taxed as the goods it carries" },
      ]}
    />
  );
}
