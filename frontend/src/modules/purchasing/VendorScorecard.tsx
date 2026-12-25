import { Link, useSearchParams } from "react-router";

import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row {
  vendor: string; vendor_id: number; vendor_name: string; order_lines: number; open_lines: number;
  value_ordered: string; value_received: string; value_returned: string; fill_rate: string | null;
  on_time_rate: string | null; average_days_late: string; return_rate: string | null; average_lead_days: string | null;
  price_variance: string; rejected_inspections: number; value_rejected: string; rejected_rate: string | null;
  failed_certificates: number; weight_claims: number; value_claimed: string; [key: string]: unknown;
}

const PARAMS: ParamDef[] = [
  { key: "start", label: "Orders from", kind: "date", initial: "-365" },
  { key: "end", label: "To", kind: "date", initial: "today" },
];

export const rate = (value: string | null) => (value === null ? "—" : `${value}%`);

/**
 * How each vendor actually behaved on the orders placed in the span: on time against the dates they were given, in
 * full, what came back, how long they take, what they billed over the price agreed, and what quality found (O725).
 * Every rate is weighted by value, so a line in tonnes counts as much as the same goods in kilogrammes. A vendor
 * never given a date is not scored punctual. Each vendor opens on the records behind its figures.
 */
export default function VendorScorecard() {
  const [search] = useSearchParams();
  const span = new URLSearchParams(Object.fromEntries(["start", "end"].flatMap((key) => {
    const value = search.get(key);
    return value ? [[key, value]] : [];
  }))).toString();
  const columns: Column<Row>[] = [
    { key: "vendor", label: "Vendor", render: (row) => (
      <Link to={`/purchasing/vendor-scorecard/${row.vendor_id}${span ? `?${span}` : ""}`}>{row.vendor_name}</Link>) },
    { key: "order_lines", label: "Lines", kind: "quantity", width: "5rem" },
    { key: "value_ordered", label: "Ordered", kind: "money", width: "9rem" },
    { key: "value_received", label: "Received", kind: "money", width: "9rem" },
    { key: "fill_rate", label: "In full", width: "6rem", render: (row) => rate(row.fill_rate) },
    { key: "on_time_rate", label: "On time", width: "6rem", render: (row) => rate(row.on_time_rate) },
    { key: "average_days_late", label: "Days late", kind: "quantity", width: "6rem" },
    { key: "average_lead_days", label: "Days to deliver", width: "7rem", render: (row) => row.average_lead_days ?? "—" },
    { key: "return_rate", label: "Returned", width: "6rem", render: (row) => rate(row.return_rate) },
    { key: "rejected_inspections", label: "Rejected", kind: "quantity", width: "6rem" },
    { key: "failed_certificates", label: "Certificates failed", kind: "quantity", width: "7rem" },
    { key: "weight_claims", label: "Weight claims", kind: "quantity", width: "6rem" },
    { key: "price_variance", label: "Billed over price", kind: "money", width: "9rem" },
    { key: "open_lines", label: "Open lines", kind: "quantity", width: "6rem" },
  ];
  return (
    <ReportView<Row[], Row>
      title="Vendor scorecard"
      endpoint="/api/purchasing/purchasing-reports/vendor-performance/"
      params={PARAMS}
      rows={(data) => data.map((row) => ({ ...row, id: row.vendor_id }))}
      columns={columns}
      empty="No order was placed in these days."
    />
  );
}
