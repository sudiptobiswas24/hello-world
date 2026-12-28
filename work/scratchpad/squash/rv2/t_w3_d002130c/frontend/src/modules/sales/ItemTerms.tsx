import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "item_label", label: "Item" },
  { key: "invoice_policy_label", label: "Bills", render: (row) => String(row.invoice_policy_label || "As the order does") },
  { key: "shipping_policy_label", label: "Ships", render: (row) => String(row.shipping_policy_label || "In parts") },
];

/** How each item bills and ships when an order line says nothing (L22): written onto the line as it is made. */
export default function ItemTerms() {
  return (
    <ListView<Row>
      title="Billing and shipping by item"
      noun={["item policy", "item policies"]}
      endpoint="/api/sales/item-sales-terms/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/item-terms/${row.id}`}
      searchHint="Item code or name"
      create={{ href: "/sales/item-terms/new", permission: "sales.add_itemsalesterms" }}
    />
  );
}
