import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "date", label: "Booked", kind: "date", width: "8rem" },
  { key: "kind_label", label: "Charge" },
  { key: "on", label: "On" },
  { key: "section_code", label: "Section", width: "6rem" },
  { key: "worked_to", label: "Worked to", kind: "date", width: "8rem" },
  { key: "amount", label: "Amount", kind: "money", width: "9rem" },
  { key: "challan_label", label: "Paid by", width: "10rem" },
  { key: "reversed", label: "", width: "7rem", render: (row) => (row.reversed ? "Reversed" : "") },
];

/**
 * Interest on TDS deducted or deposited late (s.201(1A)) and the fee on a statement filed late (s.234E), as booked:
 * each worked from the figures and due dates standing then, and paid over by challan as the tax is.
 */
export default function TdsCharges() {
  return (
    <ListView<Row>
      title="TDS interest and fees"
      noun={["charge", "charges"]}
      endpoint="/api/gst/tds-charges/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/tds-charges/${row.id}`}
      searchHint="Bill, vendor or form"
      create={{ href: "/accounts/tds-charges/new", permission: "purchasing.add_tdscharge" }}
    />
  );
}
