import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "employee_number", label: "No.", width: "6rem" },
  { key: "employee_name", label: "Name" },
  { key: "worked_on", label: "Worked", kind: "date", width: "8rem" },
  { key: "earned_by", label: "Earned by", width: "12rem", render: (row) => (row.earned_by === "overtime" ? `Overtime, ${String(row.hours)} h` : "A day off worked") },
  { key: "days", label: "Days", width: "5rem" },
  { key: "take_by", label: "Take by", kind: "date", width: "8rem" },
  { key: "voided_at", label: "", width: "6rem", render: (row) => (row.voided_at ? "Voided" : "") },
];

/** Comp-off earned by working a day off or by overtime taken as time off (L35), spent as comp-off leave. */
export default function CompOffs() {
  return (
    <ListView<Row>
      title="Comp-off"
      noun={["comp-off", "comp-offs"]}
      endpoint="/api/hr/comp-offs/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/comp-offs/${row.id}`}
      create={{ href: "/payroll/comp-offs/new", permission: "hr.add_compoffgrant" }}
    />
  );
}
