import { RecordScreen } from "../../views/RecordScreen";
import { SECTION } from "../accounts/refs";

/** One rate from the day it applies. A changed figure waits for the accountant's confirmation again. */
export default function TdsRateForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/tds-rates/"
      back="/settings/tds-rates"
      backLabel="TDS rates"
      newTitle="New rate"
      heading={(row) => `${String(row.section_code ?? "")} from ${String(row.applies_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "accounting.add_tdsrate", change: "accounting.change_tdsrate", delete: "accounting.delete_tdsrate" }}
      // Offered only where the server would take it, and why not where it would not (O556).
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "section", label: "Section", kind: "ref", ref: SECTION, show: (row) => String(row.section_code) },
        { key: "applies_from", label: "Applies from", kind: "date" },
        { key: "rate_percent", label: "Rate %", kind: "decimal", places: 4, hint: "Deducted from a party whose PAN is on file" },
        { key: "no_pan_rate_percent", label: "Without PAN %", kind: "decimal", places: 4, hint: "Section 206AA" },
        // L14: the thresholds are the row's, from its day; left empty on a new row, the section's figures.
        { key: "single_threshold", label: "One bill above", kind: "money", hint: "From this day; empty on a new row takes the section's" },
        { key: "annual_threshold", label: "The year above", kind: "money", hint: "From this day; 194Q taxes what the year passes it by" },
        { key: "authority", label: "Authority", hint: "The section or notification it comes from" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        // The figures the accountant read, so a row changed since is refused, not confirmed unseen.
        { label: "Confirm", path: "confirm", body: (_values, record) => ({ section: record.section, applies_from: record.applies_from,
            rate_percent: record.rate_percent, no_pan_rate_percent: record.no_pan_rate_percent,
            single_threshold: record.single_threshold, annual_threshold: record.annual_threshold }), permission: "accounting.confirm_tdsrate", when: (row) => !row.confirmed_on,
          done: "Confirmed: bills are deducted at it from its day" },
      ]}
    />
  );
}
