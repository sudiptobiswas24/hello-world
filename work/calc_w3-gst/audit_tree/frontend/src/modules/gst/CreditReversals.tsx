import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "date", label: "Booked", kind: "date", width: "8rem" },
  { key: "period", label: "Return", width: "6rem" },
  { key: "kind_label", label: "What" },
  { key: "number", label: "Bill or delivery", width: "10rem" },
  { key: "party_name", label: "Supplier or customer" },
  { key: "igst", label: "IGST", kind: "money", width: "8rem" },
  { key: "cgst", label: "CGST", kind: "money", width: "8rem" },
  { key: "sgst", label: "SGST", kind: "money", width: "8rem" },
  { key: "cess", label: "Cess", kind: "money", width: "7rem" },
];

/**
 * Credit taken back and given back, each with its entry and the GSTR-3B that reports it (4(B), 4(D)): on bills,
 * and on the deliveries of free samples (s.17(5)(h)), whose number and customer it shows instead.
 */
export default function CreditReversals() {
  return (
    <ListView<Row>
      title="Credit reversals"
      noun={["reversal", "reversals"]}
      endpoint="/api/gst/credit-reversals/"
      columns={columns}
      rowKey={(row) => row.id}
      searchHint="Bill, supplier's invoice or delivery"
    />
  );
}
