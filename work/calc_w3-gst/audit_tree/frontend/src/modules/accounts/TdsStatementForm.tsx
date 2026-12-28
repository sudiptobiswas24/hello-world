import { RecordScreen } from "../../views/RecordScreen";

const FORMS: [string, string][] = [
  ["26Q", "26Q, tax deducted from residents"], ["24Q", "24Q, tax deducted from salary"],
  ["27Q", "27Q, tax deducted from non-residents"], ["27EQ", "27EQ, tax collected"],
];

/** A quarter's statement recorded as filed: once, and never edited (a correction statement is filed on the portal). */
export default function TdsStatementForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/tds-statements/"
      back="/accounts/tds-statements"
      backLabel="TDS statements filed"
      newTitle="Record a statement filed"
      heading={(row) => `Form ${String(row.form ?? "")} from ${String(row.quarter_start ?? "")}`}
      state={(row) => (Number(row.late_days ?? 0) > 0 ? { label: `${String(row.late_days)} day(s) late`, tone: "warn" }
        : { label: "Filed in time", tone: "done" })}
      permissions={{ add: "accounting.add_tdsstatement" }}
      editable={() => false}
      fields={[
        { key: "form", label: "Form", kind: "choice", choices: FORMS, show: (row) => String(row.form_label ?? row.form ?? "") },
        { key: "quarter_start", label: "Quarter from", kind: "date", hint: "1 April, 1 July, 1 October or 1 January" },
        { key: "filed_on", label: "Filed on", kind: "date" },
        { key: "receipt", label: "Receipt number", hint: "The fifteen-digit token the portal gave" },
        { key: "quarter_end", label: "Quarter to", kind: "date", existingOnly: true, readOnly: true },
        { key: "due_on", label: "Due on", kind: "date", existingOnly: true, readOnly: true },
        { key: "late_days", label: "Days late", existingOnly: true, readOnly: true },
      ]}
    />
  );
}
