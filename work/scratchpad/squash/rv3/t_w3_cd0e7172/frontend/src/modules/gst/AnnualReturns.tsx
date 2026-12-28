import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "return_label", label: "Return", width: "8rem" },
  { key: "year", label: "Year", width: "7rem" },
  { key: "filed_on", label: "Filed", kind: "date", width: "9rem" },
  { key: "arn", label: "ARN" },
  { key: "not_kept", label: "Figures not kept because" },
];

/** GSTR-9 and 9C as filed on the portal, each with its figures kept as compiled that day. Never revised here. */
export default function AnnualReturns() {
  return (
    <ListView<Row>
      title="Annual returns filed"
      noun={["annual return", "annual returns"]}
      endpoint="/api/gst/annual-returns/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/annual-returns/${row.id}`}
      searchHint="ARN"
      create={{ href: "/accounts/annual-returns/new", permission: "gst.add_annualreturnfiled" }}
    />
  );
}
