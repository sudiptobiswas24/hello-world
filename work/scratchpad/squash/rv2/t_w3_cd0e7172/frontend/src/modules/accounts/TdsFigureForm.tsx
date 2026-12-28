import { RecordScreen } from "../../views/RecordScreen";

const KINDS: [string, string][] = [
  ["late_deduction_interest", "Interest on tax deducted late, % a month or part"],
  ["late_deposit_interest", "Interest on tax deposited late, % a month or part"],
  ["late_filing_fee", "Fee a day on a statement filed late"],
];

/** One figure the law charges for TDS paid or filed late, from its day. Changed, it waits for confirming again. */
export default function TdsFigureForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/tds-figures/"
      back="/settings/tds-figures"
      backLabel="TDS figures"
      newTitle="New figure"
      heading={(row) => `${String(row.kind_label ?? "")} from ${String(row.applies_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "accounting.add_tdsfigure", change: "accounting.change_tdsfigure", delete: "accounting.delete_tdsfigure" }}
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "kind", label: "Figure", kind: "choice", choices: KINDS, show: (row) => String(row.kind_label ?? "") },
        { key: "applies_from", label: "Applies from", kind: "date" },
        { key: "value", label: "Value", kind: "decimal", places: 4, hint: "A percentage a month, or rupees a day" },
        { key: "authority", label: "Authority", wide: true, hint: "The section it comes from" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        { label: "Confirm", path: "confirm", permission: "accounting.confirm_tdsfigure", when: (row) => !row.confirmed_on,
          body: (_values, record) => ({ kind: record.kind, applies_from: record.applies_from, value: record.value }),
          done: "Confirmed: worked at from its day" },
      ]}
    />
  );
}
