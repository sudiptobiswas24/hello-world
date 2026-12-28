import { Link } from "react-router";

import { sum } from "../../lib/decimal";
import { date, money } from "../../lib/format";
import { ReportView } from "../../views/ReportView";

interface Entry {
  id: number; number: string; reference: string; vendor: string; due_date: string | null; days_overdue: number;
  amount_due: string; currency: string; due_in_currency: string; kind: string;
}
interface VendorRun { vendor: string; vendor_id: number; currency: string | null; total: string; bills: Entry[] }
type Row = Entry & { key: string; id: number; vendor_id: number; [key: string]: unknown };

/**
 * What is due to vendors by a day, vendor by vendor, so somebody can decide what to pay: a proposal, not a payment.
 * Each bill opens, and Pay on it pays it. Amounts are in rupees; one in another currency also shows its own.
 */
export default function PaymentRun() {
  return (
    <ReportView<VendorRun[], Row>
      title="Payment run"
      endpoint="/api/purchasing/purchasing-reports/payment-run/"
      params={[{ key: "due_by", label: "Due by", kind: "date", initial: "today", required: true }]}
      rows={(data) => data.flatMap((run) => run.bills.map((entry) => ({
        ...entry, key: `${run.vendor_id}-${entry.kind}-${entry.id}`, vendor_id: run.vendor_id,
      })))}
      columns={[
        { key: "vendor", label: "Vendor" },
        { key: "number", label: "Bill", width: "10rem",
          render: (row) => (row.kind === "payment" ? row.number || "Payment"
            : <Link to={`/purchasing/bills/${row.id}`}>{row.number}</Link>) },
        { key: "reference", label: "Their number", width: "9rem" },
        { key: "due_date", label: "Due", width: "8rem", render: (row) => date(row.due_date) },
        { key: "days_overdue", label: "Days late", width: "6rem" },
        { key: "amount_due", label: "To pay", kind: "money", width: "9rem" },
        { key: "due_in_currency", label: "In its currency", width: "10rem",
          render: (row) => (row.currency && row.currency !== "INR" ? `${row.currency} ${money(row.due_in_currency)}` : "") },
      ]}
      foot={(rows) => ["Total", null, null, null, null, money(sum(rows.map((row) => row.amount_due))), null]}
      empty="Nothing is due to any vendor by that day."
    />
  );
}
