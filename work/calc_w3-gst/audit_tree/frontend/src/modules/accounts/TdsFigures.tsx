import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "kind_label", label: "Figure" },
  { key: "applies_from", label: "From", kind: "date", width: "8rem" },
  { key: "value", label: "Value", width: "8rem" },
  { key: "authority", label: "Authority" },
  { key: "confirmed_on", label: "", width: "9rem", render: (row) => (row.confirmed_on ? "Confirmed" : "To confirm") },
];

/** Interest on TDS deducted or deposited late and the fee a day on a statement filed late, from the day each applies. */
export default function TdsFigures() {
  return (
    <ListView<Row>
      title="TDS figures"
      noun={["figure", "figures"]}
      endpoint="/api/gst/tds-figures/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/settings/tds-figures/${row.id}`}
      create={{ href: "/settings/tds-figures/new", permission: "accounting.add_tdsfigure" }}
    />
  );
}
