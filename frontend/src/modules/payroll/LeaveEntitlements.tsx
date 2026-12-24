import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "employee_name", label: "Employee" },
  { key: "policy_code", label: "Policy" },
  { key: "year", label: "Year" },
  { key: "days", label: "Days", kind: "quantity" },
  { key: "carried_over", label: "Carried in", kind: "quantity" },
  { key: "note", label: "Note" },
];

export default function LeaveEntitlements() {
  return (
    <ListView<Row>
      title="Leave allowances"
      noun={["leave allowance", "leave allowances"]}
      endpoint="/api/hr/leave-entitlements/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/leave-entitlements/${row.id}`}
      create={{ href: "/payroll/leave-entitlements/new", permission: "hr.add_leaveentitlement" }}
      searchHint="Employee, policy or note"
    />
  );
}
