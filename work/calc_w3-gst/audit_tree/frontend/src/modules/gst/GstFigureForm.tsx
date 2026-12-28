import { RecordScreen } from "../../views/RecordScreen";

const KINDS: [string, string][] = [
  ["interest_percent", "Interest on tax paid late (% a year)"],
  ["late_fee_per_day", "Late fee a day, each Act"],
  ["nil_late_fee_per_day", "Late fee a day on a nil return, each Act"],
  ["late_fee_ceiling_1_5", "Late fee ceiling, turnover up to 1.5 crore"],
  ["late_fee_ceiling_5", "Late fee ceiling, turnover up to 5 crore"],
  ["late_fee_ceiling_above", "Late fee ceiling, turnover above 5 crore"],
  ["nil_late_fee_ceiling", "Late fee ceiling on a nil return"],
  ["einvoice_report_days", "Days to register an invoice (large turnover)"],
  ["einvoice_report_turnover", "Turnover the e-invoice window applies from"],
];

/** One figure of the GST law from the day it applies. A changed figure waits for the accountant's confirmation again. */
export default function GstFigureForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/figures/"
      back="/settings/gst-figures"
      backLabel="GST figures"
      newTitle="New figure"
      heading={(row) => `${String(row.kind_label ?? "")} from ${String(row.applies_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "gst.add_gstfigure", change: "gst.change_gstfigure", delete: "gst.delete_gstfigure" }}
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "kind", label: "Figure", kind: "choice", choices: KINDS, show: (row) => String(row.kind_label ?? "") },
        { key: "applies_from", label: "Applies from", kind: "date" },
        { key: "value", label: "Value", kind: "decimal", places: 4, hint: "A percentage, rupees, days or a turnover in rupees, as the figure says" },
        { key: "authority", label: "Authority", wide: true, hint: "The section or notification it comes from" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        // The figures the accountant read, so a row changed since is refused, not confirmed unseen.
        { label: "Confirm", path: "confirm", permission: "gst.confirm_gstfigure", when: (row) => !row.confirmed_on,
          body: (_values, record) => ({ kind: record.kind, applies_from: record.applies_from, value: record.value }),
          done: "Confirmed: worked at from its day" },
      ]}
    />
  );
}
