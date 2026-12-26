import { Link } from "react-router";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown>;
type Calendar = { rows: Row[]; as_of: string };

const STATES: Record<string, string> = { done: "Done", open: "Open", late: "Late", not_kept: "Not kept here" };

/**
 * Every due date the law sets in a span of days, each with what is still unfiled or unpaid for it, read from the
 * records that say so: the filings recorded, the challans standing, payroll's own liabilities. Nothing is kept here.
 */
export default function StatutoryCalendar() {
  return (
    <ReportView<Calendar, Row>
      title="Statutory calendar"
      endpoint="/api/gst/calendar/"
      params={[
        { key: "start", label: "From", kind: "date", initial: "month-start" },
        { key: "end", label: "To", kind: "date" },
      ]}
      rows={(data) => data.rows.map((row) => ({ ...row, state_label: STATES[String(row.state)] ?? String(row.state) }))}
      columns={[
        { key: "due_on", label: "Due", kind: "date", width: "8rem" },
        { key: "label", label: "Obligation" },
        { key: "period_start", label: "For the period from", kind: "date", width: "9rem" },
        { key: "period_end", label: "To", kind: "date", width: "8rem" },
        { key: "state_label", label: "State", width: "8rem" },
        { key: "detail", label: "What is left" },
        { key: "outstanding", label: "Outstanding", kind: "money", width: "9rem" },
        { key: "_open", label: "", width: "6rem", render: (row) => (row.screen ? <Link to={String(row.screen)}>Open</Link> : null) },
      ]}
      empty="Nothing falls due in these days."
    />
  );
}
