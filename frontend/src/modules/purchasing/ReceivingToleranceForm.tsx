import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const VENDOR: FieldDef["pick"] = { endpoint: "/api/core/parties/", permission: "core.view_party", query: { role_assignments__role: "vendor" }, label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };
const ITEM: FieldDef["pick"] = { endpoint: "/api/inventory/items/", permission: "inventory.view_item", label: (row: Row) => `${String(row.sku)} · ${String(row.name)}` };

/** One item's receiving tolerance, or one vendor's for it (O733). Lines already ordered keep what they took. */
export default function ReceivingToleranceForm() {
  return (
    <RecordScreen
      endpoint="/api/purchasing/receiving-tolerances/"
      back="/purchasing/receiving-tolerances"
      backLabel="Receiving tolerances"
      newTitle="New receiving tolerance"
      heading={(row) => `${String(row.item_label ?? "")} · ${String(row.vendor_name || "every vendor")}`}
      permissions={{ add: "purchasing.add_receivingtolerance", change: "purchasing.change_receivingtolerance", delete: "purchasing.delete_receivingtolerance" }}
      fields={[
        { key: "item", label: "Item", kind: "pick", pick: ITEM },
        { key: "vendor", label: "Vendor", kind: "pick", pick: VENDOR, hint: "Leave it empty for every vendor of the item; named, it overrides the item's for this vendor" },
        { key: "percent", label: "Tolerance %", kind: "decimal", hint: "Over or short of the quantity ordered: 0.50 for polymer by weight" },
        { key: "note", label: "Agreed", kind: "text", hint: "Where it was agreed, if anywhere" },
      ]}
    />
  );
}
