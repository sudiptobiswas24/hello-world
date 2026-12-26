import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row {
  id: number; number: string; invoice_date: string; customer_name: string; currency: string; billed: string;
  realised: string; outstanding: string; shipping_bill_text: string; shipped_on: string; from_the_invoice: boolean;
  due_by: string | null; days_overdue: number; ebrcs: string; [key: string]: unknown;
}

const PARAMS: ParamDef[] = [
  { key: "as_of", label: "As on", kind: "date" },
  { key: "show", label: "Show", kind: "choice", choices: [["", "Every export"], ["open", "Still owed"], ["overdue", "Past the FEMA period"]] },
  { key: "customer", label: "Buyer", kind: "ref", ref: {
    endpoint: "/api/core/parties/?role_assignments__role=customer", permission: "core.view_party",
    label: (row) => String(row.name), value: (row) => String(row.id) } },
];

/**
 * Export proceeds to realisation: each export's foreign currency billed, what the bank realised with its eBRCs,
 * what is still owed, and the day the FEMA period has it home by, nine months from shipment; the earliest due first.
 */
export default function ExportProceeds() {
  const columns: Column<Row>[] = [
    { key: "number", label: "Invoice", width: "9rem" },
    { key: "customer_name", label: "Buyer" },
    { key: "currency", label: "In", width: "4rem" },
    { key: "billed", label: "Billed", kind: "money", width: "8rem" },
    { key: "realised", label: "Realised", kind: "money", width: "8rem" },
    { key: "outstanding", label: "Owed", kind: "money", width: "8rem" },
    { key: "shipping_bill_text", label: "Shipping bill", render: (row) => row.shipping_bill_text || "None yet" },
    { key: "shipped_on", label: "Shipped", kind: "date", width: "8rem" },
    { key: "due_by", label: "Realise by", kind: "date", width: "8rem" },
    { key: "days_overdue", label: "Days over", width: "6rem", render: (row) => (row.days_overdue ? String(row.days_overdue) : "") },
    { key: "ebrcs", label: "eBRCs" },
  ];
  return (
    <ReportView<Row[], Row>
      title="Export proceeds"
      endpoint="/api/sales/export-proceeds/"
      params={PARAMS}
      rows={(data) => data}
      columns={columns}
      empty="No export is owed on these terms."
    />
  );
}
