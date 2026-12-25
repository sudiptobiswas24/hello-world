import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "date", label: "Date", kind: "date", sort: "date" },
  { key: "invoice_number", label: "Invoice" },
  { key: "broker_name", label: "Broker" },
  { key: "value", label: "Goods' value", kind: "money" },
  { key: "rate", label: "Rate", kind: "quantity" },
  { key: "amount", label: "Commission", kind: "money" },
  { key: "bill_number", label: "Billed on", render: (row) => String(row.bill_number || "Not yet") },
];

/** What each invoice accrued for its order's broker, and what each credit note took back (less than nothing). */
export default function BrokerCommissions() {
  return (
    <ListView<Row>
      title="Broker commission"
      noun={["commission", "commissions"]}
      endpoint="/api/sales/broker-commissions/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/invoices/${String(row.invoice)}`}
      searchHint="Broker or invoice"
      facets={[{ label: "Not yet billed", params: { unbilled: "true" } }]}
    />
  );
}
