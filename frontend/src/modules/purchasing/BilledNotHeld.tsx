import { Link } from "react-router";

import { sum } from "../../lib/decimal";
import { money } from "../../lib/format";
import { ReportView } from "../../views/ReportView";

interface Row { order: string; order_id: number; vendor: string; line_id: number; item: string; quantity: string;
  value: string; id: number; [key: string]: unknown }

/**
 * Billed for goods the company no longer holds: an order line billed beyond what it kept after a return. Each row is
 * a debit note waiting to be raised on the bill; once it is, the row goes.
 */
export default function BilledNotHeld() {
  return (
    <ReportView<Row[], Row>
      title="Billed, not held"
      endpoint="/api/purchasing/purchasing-reports/billed-not-held/"
      params={[]}
      rows={(data) => data.map((row) => ({ ...row, id: row.line_id }))}
      columns={[
        { key: "order", label: "Order", width: "10rem",
          render: (row) => <Link to={`/purchasing/orders/${row.order_id}`}>{row.order}</Link> },
        { key: "vendor", label: "Vendor" },
        { key: "item", label: "Item" },
        { key: "quantity", label: "Billed, not held", kind: "quantity", width: "9rem" },
        { key: "value", label: "Worth", kind: "money", width: "9rem" },
      ]}
      foot={(rows) => ["Total", null, null, null, money(sum(rows.map((row) => row.value)))]}
      empty="Nothing billed is missing from the shelf: every return has its debit note."
    />
  );
}
