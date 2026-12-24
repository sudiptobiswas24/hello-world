import { ListView, type Column } from "../../views/ListView";
import { clock } from "./words";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "on", label: "Day", kind: "date", width: "8rem" },
  { key: "employee_number", label: "No.", width: "6rem" },
  { key: "employee_name", label: "Name" },
  { key: "time_in", label: "In", width: "6rem", render: (row) => clock(row.time_in) },
  { key: "time_out", label: "Out", width: "6rem", render: (row) => clock(row.time_out) },
  { key: "open", label: "", width: "14rem", render: (row) => (row.open ? "Day to enter" : row.dismissed_at ? `Dismissed: ${String(row.dismissed_reason)}` : "Entered") },
];

/** Punches the reader saw with only an in or only an out: followed up until the day is entered by hand (O734). */
export default function HalfPunches() {
  return (
    <ListView<Row>
      title="Half punches"
      noun={["half punch", "half punches"]}
      endpoint="/api/hr/half-punches/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/half-punches/${row.id}`}
    />
  );
}
