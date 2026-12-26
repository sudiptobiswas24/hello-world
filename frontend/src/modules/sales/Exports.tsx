import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "Invoice", sort: "number" },
  { key: "invoice_date", label: "Date", kind: "date", sort: "invoice_date" },
  { key: "customer_name", label: "Buyer" },
  { key: "currency_code", label: "In" },
  { key: "billed", label: "Billed", kind: "money" },
  { key: "realised", label: "Realised", kind: "money" },
  { key: "outstanding", label: "Owed", kind: "money" },
  { key: "shipping_bill_text", label: "Shipping bill", render: (row) => String(row.shipping_bill_text || "None yet") },
  { key: "due_by", label: "Realise by", kind: "date" },
  { key: "days_overdue", label: "Days over", render: (row) => (row.days_overdue ? String(row.days_overdue) : "") },
];

/**
 * Posted invoices to buyers abroad, each with its shipping bill, what the bank realised against it and by when the
 * FEMA period wants the rest home.
 */
export default function Exports() {
  return (
    <ListView<Row>
      title="Export invoices"
      noun={["export invoice", "export invoices"]}
      endpoint="/api/sales/export-invoices/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/exports/${row.id}`}
      searchHint="Invoice, buyer or shipping bill number"
    />
  );
}
