import { useGet } from "../../api/hooks";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { RecordScreen } from "../../views/RecordScreen";

/** A statement kept here, by its key, with what it reports. Its form's name is its quarter's, from the server. */
export type Statement = { form: string; label: string };

/**
 * A quarter's statement recorded as filed: once, and never edited (a correction statement is filed on the portal).
 * The statements offered are the server's, by what each reports; the record reads as the law names it for its
 * quarter (the 2025 Act's form from April 2026, the 1961 Act's before), never a form's number written here (O967).
 */
export default function TdsStatementForm() {
  const forms = useGet<Statement[]>("/api/gst/tds-statements/forms/");
  if (forms.isError) return <ErrorPanel error={forms.error} retry={() => void forms.refetch()} />;
  if (!forms.data) return <div className="loading">Opening…</div>;
  return (
    <RecordScreen
      endpoint="/api/gst/tds-statements/"
      back="/accounts/tds-statements"
      backLabel="TDS statements filed"
      newTitle="Record a statement filed"
      heading={(row) => `${String(row.form_label ?? "")} from ${String(row.quarter_start ?? "")}`}
      state={(row) => (Number(row.late_days ?? 0) > 0 ? { label: `${String(row.late_days)} day(s) late`, tone: "warn" }
        : { label: "Filed in time", tone: "done" })}
      permissions={{ add: "accounting.add_tdsstatement" }}
      editable={() => false}
      fields={[
        { key: "form", label: "Statement", kind: "choice", choices: forms.data.map((one) => [one.form, one.label]),
          show: (row) => String(row.form_label ?? ""), hint: "Named on the record as the law names it for the quarter" },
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
