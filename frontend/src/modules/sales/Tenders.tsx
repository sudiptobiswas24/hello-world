import { ListView, type Column } from "../../views/ListView";
import { TENDER_STATUS } from "./tenderRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "Number" },
  { key: "reference", label: "Their tender" },
  { key: "customer_name", label: "Customer" },
  { key: "title", label: "For" },
  { key: "due_on", label: "Due", kind: "date", sort: "due_on" },
  { key: "our_total", label: "Our bid", kind: "money" },
  { key: "our_rank", label: "Rank", render: (row) => (row.our_rank ? `L${String(row.our_rank)}` : "—") },
  { key: "status", label: "Status", render: (row) => TENDER_STATUS[String(row.status)] ?? String(row.status) },
];

/** Tenders prepared, submitted and decided: the deposit paid on each, how we ranked, and what a win made. */
export default function Tenders() {
  return (
    <ListView<Row>
      title="Tenders"
      noun={["tender", "tenders"]}
      endpoint="/api/sales/tenders/"
      columns={columns}
      facets={[
        { label: "Being prepared", params: { status: "open" } },
        { label: "Submitted", params: { status: "submitted" } },
        { label: "Won", params: { status: "won" } },
        { label: "Lost", params: { status: "lost" } },
      ]}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/tenders/${row.id}`}
      searchHint="Number, their tender, title or customer"
      create={{ href: "/sales/tenders/new", permission: "sales.add_tender" }}
    />
  );
}
