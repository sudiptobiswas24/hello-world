import { ListView, type Column } from "../../views/ListView";
import { SCRIP_STATUS } from "./incentiveRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "scrip_number", label: "Scrip" },
  { key: "scrip_date", label: "Made", kind: "date", sort: "scrip_date" },
  { key: "expires_on", label: "Expires", kind: "date", sort: "expires_on" },
  { key: "status", label: "Status", render: (row) => SCRIP_STATUS[String(row.status)] ?? String(row.status) },
  { key: "face", label: "Face", kind: "money" },
  { key: "used", label: "Sold or used", kind: "money" },
  { key: "balance", label: "Left", kind: "money" },
];

/** The RoDTEP e-scrips customs credited in the ICEGATE ledger, the shipping bills each credits, and what is left. */
export default function RodtepScrips() {
  return (
    <ListView<Row>
      title="RoDTEP scrips"
      noun={["scrip", "scrips"]}
      endpoint="/api/sales/rodtep-scrips/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/rodtep-scrips/${row.id}`}
      searchHint="Scrip or shipping bill number"
      facets={[{ label: "Draft", params: { status: "draft" } }, { label: "Credited", params: { status: "credited" } }]}
      create={{ href: "/sales/rodtep-scrips/new", permission: "sales.add_incentivescrip" }}
    />
  );
}
