import { RecordScreen } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };

const PACKAGING = { endpoint: "/api/inventory/packaging-types/", permission: "inventory.view_packagingtype",
  query: { is_active: "true" }, label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };
const PARTY = { endpoint: "/api/core/parties/", permission: "core.view_party",
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/** One movement: made, and cancelled if wrong; never edited. */
export default function PackagingMovementForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/packaging-movements/"
      back="/stores/packaging-movements"
      backLabel="Packaging movements"
      newTitle="New packaging movement"
      heading={(row) => String(row.number || "Packaging movement")}
      state={(row) => (row.cancelled_at ? { label: "cancelled", tone: "draft" } : { label: "standing", tone: "done" })}
      permissions={{ add: "inventory.add_packagingmovement" }}
      editable={() => false}
      fields={[
        { key: "packaging", label: "Packaging", kind: "ref", ref: PACKAGING, createOnly: true },
        { key: "party", label: "Party", kind: "pick", pick: PARTY, createOnly: true },
        { key: "direction", label: "Way", kind: "choice", createOnly: true, choices: [
          ["sent", "Ours sent to them"], ["back", "Ours back from them"],
          ["received", "Theirs received"], ["returned", "Theirs sent back"]] },
        { key: "quantity", label: "How many", kind: "decimal", places: 0, createOnly: true },
        { key: "moved_on", label: "On", kind: "date", createOnly: true },
        { key: "document", label: "With delivery or receipt", kind: "text", createOnly: true },
        { key: "deposit_rate", label: "Deposit a unit", kind: "money", createOnly: true,
          hint: "Sent or received only. Blank: the packaging's" },
        { key: "deposit_amount", label: "Deposit moved", kind: "money", readOnly: true, existingOnly: true },
        { key: "note", label: "Note", kind: "text", wide: true, createOnly: true },
        { key: "cancel_reason", label: "Cancelled because", kind: "text", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Cancel", path: "cancel", permission: "inventory.change_packagingmovement", danger: true,
          when: (row) => !row.cancelled_at, done: "Cancelled",
          fields: [{ key: "reason", label: "Why", kind: "text" }] },
      ]}
    />
  );
}
