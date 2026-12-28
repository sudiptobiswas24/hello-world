import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "obligation_label", label: "Obligation" },
  { key: "region", label: "State", width: "5rem" },
  { key: "period_end_month", label: "Periods ending", width: "8rem",
    render: (row) => (Number(row.period_end_month) ? `Month ${String(row.period_end_month)}` : "Every period") },
  { key: "months_after", label: "Months after", width: "7rem" },
  { key: "day", label: "Day", width: "5rem" },
  { key: "applies_from", label: "From", kind: "date", width: "8rem" },
  { key: "authority", label: "Authority" },
  { key: "confirmed_on", label: "", width: "8rem", render: (row) => (row.confirmed_on ? "Confirmed" : "To confirm") },
];

/**
 * The day the law sets for paying or filing each obligation, for periods from a day: a notification extending a due
 * date is a new row, read once the accountant confirms it. The calendar, the TDS interest and the set-off read these.
 */
export default function DueDates() {
  return (
    <ListView<Row>
      title="Due dates"
      noun={["due date", "due dates"]}
      endpoint="/api/gst/due-dates/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/settings/due-dates/${row.id}`}
      create={{ href: "/settings/due-dates/new", permission: "accounting.add_duedaterule" }}
    />
  );
}
