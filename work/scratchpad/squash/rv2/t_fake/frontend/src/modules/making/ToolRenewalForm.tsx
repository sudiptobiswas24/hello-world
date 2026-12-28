import { RecordScreen } from "../../views/RecordScreen";
import { TOOL } from "./refs";

/**
 * One re-engraving: the day a cylinder came back and its life started again (O724). Never edited: one entered on
 * the wrong day or cylinder is voided, and the life counts from the one before again.
 */
export default function ToolRenewalForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/tool-renewals/"
      back="/making/re-engravings"
      backLabel="Re-engravings"
      newTitle="New re-engraving"
      heading={(row) => `${String(row.tool_code)} re-engraved ${String(row.renewed_on)}`}
      state={(row) => (row.voided_at ? { label: "Voided", tone: "draft" } : null)}
      permissions={{ add: "manufacturing.add_toolrenewal" }}
      fields={[
        { key: "tool", label: "Tool", kind: "ref", ref: TOOL, createOnly: true, show: (row) => String(row.tool_code) },
        { key: "renewed_on", label: "Back from the engraver on", kind: "date", createOnly: true,
          hint: "Everything booked from this day counts against the new engraving" },
        { key: "reference", label: "Engraver's challan", createOnly: true },
        { key: "notes", label: "Notes", createOnly: true },
        { key: "status_before_label", label: "Status before", readOnly: true, existingOnly: true },
        { key: "voided_reason", label: "Why voided", readOnly: true, existingOnly: true },
      ]}
      actions={[{
        label: "Void", path: "void", permission: "manufacturing.change_toolrenewal", danger: true,
        when: (row) => !row.voided_at, done: "Voided; its life counts from the re-engraving before",
        fields: [{ key: "reason", label: "Why", kind: "text" }],
      }]}
    />
  );
}
