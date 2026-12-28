import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "No.", width: "6rem" },
  { key: "name", label: "Name" },
  { key: "left_on", label: "Left", kind: "date", width: "8rem" },
  { key: "due_on", label: "Due", kind: "date", width: "8rem" },
  { key: "net", label: "Net", kind: "money", width: "9rem" },
  { key: "paid", label: "", width: "9rem",
    render: (row) => (row.voided_at ? "Voided" : row.paid ? "Paid" : Number(row.days_late) > 0 ? `${String(row.days_late)} days late` : "To pay") },
];

/** Full-and-final settlements of leavers (L34), due two working days after the leaving day. */
export default function Settlements() {
  return (
    <ListView<Row>
      title="Full and final settlements"
      noun={["settlement", "settlements"]}
      endpoint="/api/hr/final-settlements/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/final-settlements/${row.id}`}
      create={{ href: "/payroll/final-settlements/new", permission: "hr.add_fullandfinalsettlement" }}
    />
  );
}
