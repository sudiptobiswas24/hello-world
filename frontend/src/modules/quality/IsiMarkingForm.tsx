import { date } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { BIS_LICENCE, LOT, PERSON } from "./refs";

type Row = Record<string, unknown>;

const STATES: Record<string, string> = { passed: "Passed", missing: "Missing", failed: "Failed" };

/**
 * One lot marked with the ISI mark (L29). Refused when the licence does not cover it, when the lot has fewer bags,
 * or when a test the scheme asks before marking is missing or failed. Never edited: one entered wrong is voided.
 */
export default function IsiMarkingForm() {
  return (
    <RecordScreen
      endpoint="/api/quality/isi-markings/"
      back="/quality/isi-markings"
      backLabel="ISI marking register"
      newTitle="Mark a lot"
      heading={(row) => `${String(row.lot_code)} · ${String(row.bags)} bags marked ${date(row.marked_on as string)}`}
      state={(row) => (row.voided_at ? { label: "Voided", tone: "draft" } : null)}
      permissions={{ add: "quality.add_isimarking" }}
      fields={[
        { key: "licence", label: "Licence", kind: "ref", ref: BIS_LICENCE, createOnly: true, show: (row) => String(row.licence_number) },
        { key: "lot", label: "Lot", kind: "pick", pick: LOT, createOnly: true, show: (row) => `${String(row.lot_code)} · ${String(row.sku)}` },
        { key: "marked_on", label: "Marked on", kind: "date", createOnly: true },
        { key: "bags", label: "Bags marked", kind: "integer", createOnly: true },
        { key: "marked_by", label: "Marked by", kind: "pick", pick: PERSON, createOnly: true, show: (row) => String(row.marked_by_name || "") },
        { key: "notes", label: "Notes", createOnly: true },
        { key: "voided_reason", label: "Why voided", readOnly: true, existingOnly: true },
      ]}
      panels={[{
        title: "Tested before marking", permission: "quality.view_isimarking", endpoint: "", query: () => ({}),
        rows: (record) => ((record.checks as Row[]) ?? []).map((row, n) => ({ ...row, id: n + 1 })),
        columns: [
          { key: "characteristic", label: "Test", render: (row: Row) => `${String(row.characteristic)} · ${String(row.name)}` },
          { key: "state", label: "Result", width: "7rem", render: (row: Row) => STATES[String(row.state)] ?? String(row.state) },
          { key: "lot", label: "Lot tested", width: "8rem", render: (row: Row) => String(row.lot ?? "") },
          { key: "number", label: "Inspection", width: "10rem", render: (row: Row) => String(row.number ?? "") },
          { key: "inspected_on", label: "On", width: "8rem", render: (row: Row) => (row.inspected_on ? date(row.inspected_on as string) : "") },
          { key: "before_marking", label: "Holds the mark", width: "8rem", render: (row: Row) => (row.before_marking ? "Yes" : "No") },
        ],
      }]}
      actions={[{
        label: "Void", path: "void", permission: "quality.change_isimarking", danger: true,
        when: (row) => !row.voided_at, done: "Voided; its bags may be marked again",
        fields: [{ key: "reason", label: "Why", kind: "text" }],
      }]}
    />
  );
}
