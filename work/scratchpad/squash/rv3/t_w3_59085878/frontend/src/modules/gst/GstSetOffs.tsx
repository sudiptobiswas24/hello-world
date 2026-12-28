import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "period", label: "Return", width: "7rem" },
  { key: "date", label: "Set off", kind: "date", width: "8rem" },
  { key: "cpin", label: "CPIN", width: "11rem" },
  { key: "cash_total", label: "Paid in cash", kind: "money", width: "10rem" },
  { key: "voided", label: "", width: "6rem", render: (row) => (row.voided ? "Voided" : "") },
];

/** Each month's output tax paid from the credit ledger and in cash by challan (PMT-06). */
export default function GstSetOffs() {
  return (
    <ListView<Row>
      title="GST set-offs"
      noun={["set-off", "set-offs"]}
      endpoint="/api/gst/set-offs/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/gst-set-offs/${row.id}`}
      searchHint="Month or CPIN"
      create={{ href: "/accounts/gst-set-offs/new", permission: "gst.add_gstsetoff" }}
    />
  );
}
