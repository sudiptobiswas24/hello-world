import { RecordScreen } from "../../views/RecordScreen";

/** One HSN's GST rate from the day the law sets it. A changed rate waits for the accountant's confirmation again. */
export default function GstRateForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/rates/"
      back="/settings/gst-rates"
      backLabel="GST rates"
      newTitle="New rate"
      heading={(row) => `${String(row.hsn ?? "")} from ${String(row.applies_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "gst.add_gstrate", change: "gst.change_gstrate", delete: "gst.delete_gstrate" }}
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "hsn", label: "HSN", hint: "Two to eight digits; the longest that begins an invoice line's HSN applies" },
        { key: "description", label: "Goods", wide: true },
        { key: "applies_from", label: "Applies from", kind: "date" },
        { key: "rate_percent", label: "Rate %", kind: "decimal", places: 4, hint: "IGST, or CGST and SGST together" },
        { key: "authority", label: "Authority", wide: true, hint: "The notification and its entry" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        { label: "Confirm", path: "confirm", permission: "gst.confirm_gstrate", when: (row) => !row.confirmed_on,
          body: (_values, record) => ({ hsn: record.hsn, applies_from: record.applies_from, rate_percent: record.rate_percent }),
          done: "Confirmed: invoices are registered at it from its day" },
      ]}
    />
  );
}
