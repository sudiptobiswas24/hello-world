import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "bill_number", label: "Bill", width: "9rem" },
  { key: "vendor_name", label: "Supplier" },
  { key: "line_description", label: "Line" },
  { key: "clause_label", label: "Blocked by" },
  { key: "reason", label: "Why" },
];

/** Bill lines whose tax section 17(5) gives no credit for: claimed and taken back in the same return. */
export default function BlockedCredits() {
  return (
    <ListView<Row>
      title="Blocked credit (s.17(5))"
      noun={["blocked line", "blocked lines"]}
      endpoint="/api/gst/blocked-credits/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/blocked-credits/${row.id}`}
      searchHint="Bill, supplier's invoice or reason"
      create={{ href: "/accounts/blocked-credits/new", permission: "gst.add_blockedcredit" }}
    />
  );
}
