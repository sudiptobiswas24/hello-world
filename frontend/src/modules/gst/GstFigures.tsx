import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "kind_label", label: "Figure" },
  { key: "applies_from", label: "From", kind: "date", width: "8rem" },
  { key: "value", label: "Value", width: "9rem" },
  { key: "authority", label: "Authority" },
  { key: "confirmed_on", label: "", width: "9rem", render: (row) => (row.confirmed_on ? "Confirmed" : "To confirm") },
];

/**
 * The figures the GST law sets from a day (L14): interest on tax paid late, the late fee and its ceilings, the
 * e-invoice reporting window. A new notification is a new row from its day, worked at once the accountant confirms.
 */
export default function GstFigures() {
  return (
    <ListView<Row>
      title="GST figures"
      noun={["figure", "figures"]}
      endpoint="/api/gst/figures/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/settings/gst-figures/${row.id}`}
      create={{ href: "/settings/gst-figures/new", permission: "gst.add_gstfigure" }}
    />
  );
}
