import { RecordScreen } from "../../views/RecordScreen";

const RETURNS: [string, string][] = [["gstr9", "GSTR-9, the annual return"], ["gstr9c", "GSTR-9C, the reconciliation"]];

/**
 * An annual return recorded as filed: once the year has ended and its twelve GSTR-1 and GSTR-3B are recorded, 9C after
 * 9. Its figures are kept as compiled that day; it is never edited, as the portal never revises one.
 */
export default function AnnualReturnForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/annual-returns/"
      back="/accounts/annual-returns"
      backLabel="Annual returns filed"
      newTitle="Record an annual return filed"
      heading={(row) => `${String(row.return_label ?? "")} ${String(row.year ?? "")}`}
      state={(row) => (row.figures_kept ? { label: "Figures kept", tone: "done" } : { label: "Figures not kept", tone: "warn" })}
      permissions={{ add: "gst.add_annualreturnfiled" }}
      editable={() => false}
      fields={[
        { key: "return_name", label: "Return", kind: "choice", choices: RETURNS, show: (row) => String(row.return_label ?? row.return_name ?? "") },
        { key: "year_start", label: "Year from", kind: "date", hint: "The financial year's first day, 1 April" },
        { key: "filed_on", label: "Filed on", kind: "date" },
        { key: "arn", label: "ARN", hint: "The acknowledgement the portal gave" },
        { key: "not_kept", label: "Figures not kept because", existingOnly: true, readOnly: true },
      ]}
    />
  );
}
