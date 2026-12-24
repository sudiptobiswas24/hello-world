import { RecordScreen } from "../../views/RecordScreen";
import { MONEY_ACCOUNT } from "../purchasing/refs";
import { HEAD_COLUMNS, headRows, type Working } from "./setoff";

/**
 * A month's set-off as made: the output tax paid from the credit ledger in the law's order, the rest by challan
 * from the bank with interest and late fee, all kept as worked out on the day. Booked in error, it is voided
 * (the latest one only: the next month opened from what it left) and made again.
 */
export default function GstSetOffForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/set-offs/"
      back="/accounts/gst-set-offs"
      backLabel="GST set-offs"
      newTitle="Set off a month's GST"
      heading={(row) => `GST set-off ${String(row.period ?? "")}`}
      state={(row) => (row.voided ? { label: "Voided", tone: "void" } : { label: "Set off", tone: "done" })}
      permissions={{ add: "gst.add_gstsetoff" }}
      editable={() => false}
      fields={[
        { key: "period", label: "Return of", hint: "The month as YYYY-MM, e.g. 2026-10" },
        { key: "date", label: "Set off on", kind: "date" },
        { key: "bank_account", label: "Challan paid from", kind: "pick", pick: MONEY_ACCOUNT,
          hint: "Needed when any of it is paid in cash" },
        { key: "cpin", label: "CPIN", hint: "The challan's fourteen digits, when cash is paid" },
        { key: "cash_total", label: "Paid in cash", kind: "money", existingOnly: true, readOnly: true },
      ]}
      panels={[{
        title: "How it was paid", permission: "gst.view_gstsetoff", endpoint: "", query: () => ({}),
        rows: (record) => (record.figures ? headRows(record.figures as Working) : []).map((row, index) => ({ ...row, id: index + 1 })),
        columns: HEAD_COLUMNS,
      }]}
      actions={[
        { label: "Void", path: "void", permission: "gst.add_gstsetoff", danger: true, when: (row) => !row.voided,
          done: "Voided: its entry is reversed, and the month may be set off again" },
      ]}
    />
  );
}
