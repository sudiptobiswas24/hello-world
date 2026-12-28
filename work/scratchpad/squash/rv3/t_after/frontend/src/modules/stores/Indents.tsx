import { date } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Indent { id: number; number: string; indent_date: string; department_name: string; machine: string; status: string; [key: string]: unknown }

const STATES: Record<string, string> = { draft: "Draft", approved: "Approved", closed: "Closed", cancelled: "Cancelled" };

const columns: Column<Indent>[] = [
  { key: "number", label: "Number", width: "10rem", sort: "number", render: (row) => row.number || "Draft" },
  { key: "indent_date", label: "Date", width: "8rem", sort: "indent_date", render: (row) => date(row.indent_date) },
  { key: "department_name", label: "Department" },
  { key: "machine", label: "Machine", width: "8rem" },
  { key: "status", label: "State", width: "7rem", render: (row) => STATES[row.status] ?? row.status },
];

/** A department's request slip on stores: approved, then filled from the shelf, the rest passed to purchase. */
export default function Indents() {
  return (
    <ListView<Indent>
      title="Indents"
      noun={["indent", "indents"]}
      endpoint="/api/inventory/indents/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/stores/indents/${row.id}`}
      searchHint="Number, machine, notes"
      facets={[{ label: "To approve", params: { status: "draft" } }, { label: "To fill", params: { status: "approved" } }]}
      create={{ href: "/stores/indents/new", permission: "inventory.add_indent" }}
    />
  );
}
