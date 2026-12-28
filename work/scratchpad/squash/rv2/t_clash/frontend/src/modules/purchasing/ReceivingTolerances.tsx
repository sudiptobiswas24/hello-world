import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "item_label", label: "Item" },
  { key: "vendor_name", label: "Vendor", render: (row) => String(row.vendor_name || "Every vendor") },
  { key: "percent", label: "Either way", width: "8rem", render: (row) => `${String(row.percent)}%` },
  { key: "note", label: "Agreed" },
];

/**
 * How far over or short of the quantity ordered each item may arrive (O733): over it within this is received and
 * billed, short of it within this the order line is met. An order line takes its item's, or the vendor's for it,
 * as it is saved, and keeps it.
 */
export default function ReceivingTolerances() {
  return (
    <ListView<Row>
      title="Receiving tolerances"
      noun={["receiving tolerance", "receiving tolerances"]}
      endpoint="/api/purchasing/receiving-tolerances/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/purchasing/receiving-tolerances/${row.id}`}
      searchHint="Item or vendor"
      create={{ href: "/purchasing/receiving-tolerances/new", permission: "purchasing.add_receivingtolerance" }}
    />
  );
}
