import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "occurred_on", label: "On", kind: "date", width: "8rem" },
  { key: "occurred_time", label: "At", width: "5rem" },
  { key: "who", label: "Person hurt" },
  { key: "place", label: "Where" },
  { key: "fatal", label: "", width: "5rem", render: (row) => (row.fatal ? "Fatal" : row.dangerous_occurrence ? "Dangerous occurrence" : "") },
  { key: "status", label: "", width: "7rem", render: (row) => (row.status === "reported" ? "Reported" : row.status === "voided" ? "Voided" : "Draft") },
];

/** Accidents and dangerous occurrences: drafted, reported on Form 18, the return to work entered. */
export default function Accidents() {
  return (
    <ListView<Row>
      title="Accidents"
      noun={["accident", "accidents"]}
      endpoint="/api/hr/accidents/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/accidents/${row.id}`}
      create={{ href: "/payroll/accidents/new", permission: "hr.add_accident" }}
    />
  );
}
