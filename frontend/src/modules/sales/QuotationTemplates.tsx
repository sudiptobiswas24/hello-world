import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "name", label: "Template", sort: "name" },
  { key: "notes", label: "For" },
  { key: "is_active", label: "In use", render: (row) => (row.is_active ? "Yes" : "No") },
];

/** The rows a kind of offer usually carries, added to a draft quotation at once. */
export default function QuotationTemplates() {
  return (
    <ListView<Row>
      title="Quotation templates"
      noun={["template", "templates"]}
      endpoint="/api/sales/quotation-templates/"
      columns={columns}
      facets={[{ label: "In use", params: { is_active: "true" } }, { label: "Retired", params: { is_active: "false" } }]}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/quotation-templates/${row.id}`}
      searchHint="Name"
      create={{ href: "/sales/quotation-templates/new", permission: "sales.add_quotationtemplate" }}
    />
  );
}
