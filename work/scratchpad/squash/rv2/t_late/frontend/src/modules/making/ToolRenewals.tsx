import { ListView, type Column } from "../../views/ListView";

interface Renewal { id: number; tool_code: string; renewed_on: string; reference: string; voided_at: string | null; [key: string]: unknown }

const columns: Column<Renewal>[] = [
  { key: "renewed_on", label: "Back on", kind: "date", sort: "renewed_on", width: "10rem" },
  { key: "tool_code", label: "Tool", width: "10rem" },
  { key: "reference", label: "Engraver's challan" },
  { key: "voided_at", label: "", width: "8rem", render: (row) => (row.voided_at ? "Voided" : "") },
];

/** Every cylinder back from the engraver: the day each one's life starts again (O724). */
export default function ToolRenewals() {
  return (
    <ListView<Renewal>
      title="Re-engravings"
      noun={["re-engraving", "re-engravings"]}
      endpoint="/api/manufacturing/tool-renewals/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/making/re-engravings/${row.id}`}
      searchHint="Tool code or challan"
      facets={[{ label: "Standing", params: { voided_at__isnull: "true" } }]}
      create={{ href: "/making/re-engravings/new", permission: "manufacturing.add_toolrenewal" }}
    />
  );
}
