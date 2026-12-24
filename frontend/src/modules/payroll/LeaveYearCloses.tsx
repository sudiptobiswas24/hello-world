import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "policy_code", label: "Policy" },
  { key: "year", label: "Year" },
  { key: "created_at", label: "Closed", kind: "date" },
  { key: "reopened_at", label: "Reopened", kind: "date" },
];

export default function LeaveYearCloses() {
  return (
    <ListView<Row>
      title="Leave year ends"
      noun={["leave year end", "leave year ends"]}
      endpoint="/api/hr/leave-year-closes/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/leave-year-closes/${row.id}`}
      create={{ href: "/payroll/leave-year-closes/new", permission: "hr.add_leaveyearclose" }}
    />
  );
}
