import { ListView, type Column } from "../../views/ListView";
import { CLAIM_STATUS } from "./exportRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "Claim", render: (row) => String(row.number || "Draft") },
  { key: "claim_date", label: "Date", kind: "date", sort: "claim_date" },
  { key: "status", label: "Status", render: (row) => CLAIM_STATUS[String(row.status)] ?? String(row.status) },
  { key: "total", label: "IGST claimed", kind: "money" },
  { key: "received", label: "Refunded", kind: "money" },
  { key: "left", label: "Still to come", kind: "money" },
];

/** Shipping bills whose IGST the plant paid on exports, claimed back from customs, and what customs refunded. */
export default function IgstRefundClaims() {
  return (
    <ListView<Row>
      title="IGST refund claims"
      noun={["refund claim", "refund claims"]}
      endpoint="/api/sales/igst-refund-claims/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/igst-refunds/${row.id}`}
      searchHint="Claim or shipping bill number"
      facets={[{ label: "Draft", params: { status: "draft" } }, { label: "Lodged", params: { status: "lodged" } }]}
      create={{ href: "/sales/igst-refunds/new", permission: "sales.add_igstrefundclaim" }}
    />
  );
}
