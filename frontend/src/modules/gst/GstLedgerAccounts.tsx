import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "turnover_band", label: "Turnover band", width: "10rem" },
  { key: "opening_igst", label: "Opening IGST credit", kind: "money", width: "11rem" },
  { key: "opening_cgst", label: "Opening CGST credit", kind: "money", width: "11rem" },
  { key: "opening_sgst", label: "Opening SGST credit", kind: "money", width: "11rem" },
  { key: "updated_at", label: "Changed", kind: "date", width: "8rem" },
];

/** The accounts the credit ledger's entries post to, set up once by the Controller. */
export default function GstLedgerAccounts() {
  return (
    <ListView<Row>
      title="GST ledger accounts"
      noun={["setting", "settings"]}
      endpoint="/api/gst/ledger-accounts/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/gst-ledger-accounts/${row.id}`}
      create={{ href: "/accounts/gst-ledger-accounts/new", permission: "gst.add_gstledgers" }}
    />
  );
}
