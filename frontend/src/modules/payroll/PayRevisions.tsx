import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "employee_name", label: "Employee" },
  { key: "component_code", label: "Component" },
  { key: "effective_from", label: "From", kind: "date" },
  { key: "replaced_amount", label: "Was", kind: "money" },
  { key: "amount", label: "Now", kind: "money" },
  { key: "withdrawn_at", label: "Withdrawn", kind: "date" },
];

export default function PayRevisions() {
  return (
    <ListView<Row>
      title="Pay revisions"
      noun={["pay revision", "pay revisions"]}
      endpoint="/api/hr/pay-revisions/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/pay-revisions/${row.id}`}
      create={{ href: "/payroll/pay-revisions/new", permission: "hr.add_payrevision" }}
      searchHint="Employee"
    />
  );
}
