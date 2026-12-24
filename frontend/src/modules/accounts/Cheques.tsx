import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const COLUMNS: Column<Row>[] = [
  { key: "cheque_date", label: "Dated", kind: "date", sort: "cheque_date", width: "8rem" },
  { key: "cheque_number", label: "Cheque", width: "8rem" },
  { key: "party_name", label: "From or to" },
  { key: "drawn_on", label: "Drawn on", width: "10rem" },
  { key: "direction", label: "", width: "7rem", render: (row) => (row.direction === "receipt" ? "Received" : "Issued") },
  { key: "received_on", label: "In hand since", kind: "date", width: "8rem" },
  { key: "amount", label: "Amount", kind: "money", width: "9rem" },
];

/**
 * The register of cheques held (L19): every cheque entered and not yet deposited, soonest date first. Each opens
 * as its receipt or payment, where it is deposited on or after its date. The morning checks name the ones due.
 */
export default function Cheques() {
  return (
    <ListView<Row>
      title="Cheques held"
      noun={["cheque", "cheques"]}
      endpoint="/api/accounting/payments/"
      fixed={{ held: "true" }}
      columns={COLUMNS}
      rowKey={(row) => row.id}
      rowHref={(row) => (row.direction === "receipt" ? `/sales/receipts/${row.id}` : `/purchasing/payments/${row.id}`)}
      searchHint="Party, number or reference"
      facets={[
        { label: "Due for deposit", params: { due: "true" } },
        { label: "Received", params: { direction: "receipt" } },
        { label: "Issued", params: { direction: "disbursement" } },
      ]}
    />
  );
}
