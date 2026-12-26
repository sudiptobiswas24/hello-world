import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "File", width: "10rem", sort: "number" },
  { key: "value_date", label: "Value date", kind: "date", width: "8rem", sort: "value_date" },
  { key: "mode", label: "Mode", width: "5rem", render: (row) => String(row.mode ?? "").toUpperCase() },
  { key: "bank_account_name", label: "Paid from" },
  { key: "total", label: "Total", kind: "money", width: "10rem", sort: "total" },
  { key: "sent", label: "Sent", width: "8rem", render: (row) => (row.sent ? "Sent" : "Not sent") },
];

/**
 * Vendor payments by bank file: draft payments written in the bank's bulk-upload layout (NEFT or RTGS), paid to each
 * vendor's confirmed account, posted when the file is marked sent; a transfer the bank sends back is returned on its
 * row, as a bounced cheque is.
 */
export default function VendorFiles() {
  return (
    <ListView<Row>
      title="Vendor bank files"
      noun={["file", "files"]}
      endpoint="/api/accounting/vendor-transfer-files/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/vendor-files/${row.id}`}
      create={{ href: "/accounts/vendor-files/new", permission: "accounting.add_vendortransferfile" }}
      searchHint="File number or narration"
    />
  );
}
