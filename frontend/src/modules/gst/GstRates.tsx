import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "hsn", label: "HSN", width: "8rem" },
  { key: "description", label: "Goods" },
  { key: "applies_from", label: "From", kind: "date", width: "8rem" },
  { key: "rate_percent", label: "Rate %", width: "6rem" },
  { key: "authority", label: "Authority" },
  { key: "confirmed_on", label: "", width: "9rem", render: (row) => (row.confirmed_on ? "Confirmed" : "To confirm") },
];

/** The GST rate the law sets for an HSN from a day (L14): an invoice is registered only at the rate of its own day. */
export default function GstRates() {
  return (
    <ListView<Row>
      title="GST rates"
      noun={["rate", "rates"]}
      endpoint="/api/gst/rates/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/settings/gst-rates/${row.id}`}
      create={{ href: "/settings/gst-rates/new", permission: "gst.add_gstrate" }}
    />
  );
}
