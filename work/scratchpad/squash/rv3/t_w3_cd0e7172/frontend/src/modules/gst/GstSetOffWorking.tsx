import { ReportView } from "../../views/ReportView";
import { HEAD_COLUMNS, headRows, type HeadRow, type Working } from "./setoff";

/**
 * What a month's set-off would do on a day: output tax paid from the credit ledger in the order of s.49(5) and
 * Rule 88A, the rest in cash with interest and late fee. Nothing is booked here; the challan is paid from GST
 * set-offs.
 */
export default function GstSetOffWorking() {
  return (
    <ReportView<Working, HeadRow>
      title="GST set-off working"
      endpoint="/api/gst/set-offs/working/"
      params={[
        { key: "month", label: "Return of", kind: "date", required: true },
        { key: "date", label: "Set off on", kind: "date", initial: "today", required: true },
      ]}
      send={(values) => ({ period: (values.month ?? "").slice(0, 7), date: values.date ?? "" })}
      rows={headRows}
      above={(working) => (
        <p>
          Due {working.due_date}; {working.days_late ? `${working.days_late} day(s) late` : "on time"}.{" "}
          {working.filed ? "Worked from the GSTR-3B as filed." : "The GSTR-3B is not filed yet: worked from it as it stands."}
        </p>
      )}
      columns={HEAD_COLUMNS}
      waiting="Choose a day in the month whose return is set off."
    />
  );
}
