import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  // The person by number and name and the kind as it is said: the list read "9" and "advance" (hr5).
  { key: "employee_name", label: "Employee", render: (row) => `${String(row.employee_number)} · ${String(row.employee_name)}` },
  { key: "kind_label", label: "Kind", width: "9rem" },
  { key: "amount", label: "Given", kind: "money", width: "9rem" },
  { key: "instalment", label: "A run", kind: "money", width: "9rem" },
  { key: "recovered", label: "Recovered", kind: "money", width: "9rem" },
  { key: "balance", label: "Left", kind: "money", width: "9rem" },
  { key: "recover_from", label: "From", kind: "date", width: "8rem" },
];

export default function Advances() {
  return (
    <ListView<Row>
      title="Advances and loans"
      noun={["advance", "advances"]}
      endpoint="/api/hr/salary-advances/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/advances/${row.id}`}
      create={{ href: "/payroll/advances/new", permission: "hr.add_salaryadvance" }}
    />
  );
}
