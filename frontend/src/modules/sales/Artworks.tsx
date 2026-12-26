import { ListView, type Column } from "../../views/ListView";
import { VERSION_STATUS } from "./artworkRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "title", label: "Artwork", sort: "title" },
  { key: "customer_name", label: "Customer" },
  { key: "item_sku", label: "Bag", render: (row) => `${String(row.item_sku)} · ${String(row.item_name)}` },
  { key: "latest_number", label: "Latest", render: (row) => (row.latest_number ? `v${String(row.latest_number)}` : "—") },
  { key: "latest_status", label: "Its state", render: (row) => VERSION_STATUS[String(row.latest_status)] ?? "Nothing drawn" },
];

/** Each printed bag's artwork for a customer, and where its latest version stands with them. */
export default function Artworks() {
  return (
    <ListView<Row>
      title="Artwork"
      noun={["artwork", "artworks"]}
      endpoint="/api/sales/artworks/"
      columns={columns}
      facets={[
        { label: "In use", params: { is_active: "true" } },
        { label: "Retired", params: { is_active: "false" } },
      ]}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/artworks/${row.id}`}
      searchHint="Title, customer or bag"
      create={{ href: "/sales/artworks/new", permission: "sales.add_artwork" }}
    />
  );
}
