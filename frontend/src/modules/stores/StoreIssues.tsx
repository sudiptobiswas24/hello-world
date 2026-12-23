import { date, money } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Issue { id: number; number: string; issue_date: string; department_name: string; cost_centre_name: string; machine: string; receiver_name: string; total_value?: string; posted: boolean; [key: string]: unknown }

const columns: Column<Issue>[] = [
  { key: "number", label: "Number", width: "10rem", sort: "number", render: (row) => row.number || "Draft" },
  { key: "issue_date", label: "Date", width: "8rem", sort: "issue_date", render: (row) => date(row.issue_date) },
  { key: "department_name", label: "Department" },
  { key: "cost_centre_name", label: "Cost centre" },
  { key: "machine", label: "Machine", width: "8rem" },
  { key: "receiver_name", label: "Taken by" },
  // Left out of the answer for whoever does not read stock value (O331): blank, not nothing.
  { key: "total_value", label: "Value", kind: "money", width: "9rem", render: (row) => (row.total_value === undefined ? "" : money(row.total_value)) },
  { key: "state", label: "State", width: "6rem", render: (row) => (row.posted ? "Posted" : "Draft") },
];

/** Stock handed over the counter to a department, charged to its cost centre; what comes back is a return. */
export default function StoreIssues() {
  return (
    <ListView<Issue>
      title="Store issues"
      noun={["issue", "issues"]}
      endpoint="/api/inventory/store-issues/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/stores/issues/${row.id}`}
      searchHint="Number, machine, memo"
      facets={[{ label: "Draft", params: { posted: "false" } }]}
      create={{ href: "/stores/issues/new", permission: "inventory.add_storeissue" }}
    />
  );
}
