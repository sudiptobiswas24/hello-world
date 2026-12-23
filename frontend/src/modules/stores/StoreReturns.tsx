import { date } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Return { id: number; number: string; return_date: string | null; issue_number: string; posted: boolean; [key: string]: unknown }

const columns: Column<Return>[] = [
  { key: "number", label: "Number", width: "10rem", sort: "number", render: (row) => row.number || "Draft" },
  { key: "return_date", label: "Date", width: "8rem", sort: "return_date", render: (row) => (row.return_date ? date(row.return_date) : "") },
  { key: "issue_number", label: "Issue" },
  { key: "state", label: "State", width: "6rem", render: (row) => (row.posted ? "Posted" : "Draft") },
];

/** What came back to stores from an issue. A return is made from its issue (Take some back). */
export default function StoreReturns() {
  return (
    <ListView<Return>
      title="Returns to stores"
      noun={["return", "returns"]}
      endpoint="/api/inventory/store-returns/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/stores/issue-returns/${row.id}`}
      searchHint="Number, memo"
      facets={[{ label: "Draft", params: { posted: "false" } }]}
    />
  );
}
