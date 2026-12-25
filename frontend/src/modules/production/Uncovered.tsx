import { quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

/**
 * The planner's morning list (demand.uncovered): every customer line with something nobody has started making,
 * what was ordered, what runs already carry, and what is left for nobody.
 */
export default function Uncovered() {
  const columns: Column<Row>[] = [
    { key: "sales_order", label: "Order", width: "10rem" },
    { key: "item", label: "Item", width: "10rem" },
    { key: "name", label: "Name" },
    { key: "ordered", label: "Ordered", kind: "quantity", width: "9rem", render: (row) => quantity(row.ordered as string) },
    { key: "on_work_orders", label: "On runs", kind: "quantity", width: "9rem", render: (row) => quantity(row.on_work_orders as string) },
    { key: "uncovered", label: "Nobody making", kind: "quantity", width: "9rem", render: (row) => quantity(row.uncovered as string) },
  ];
  return (
    <ReportView<Row[], Row>
      title="Orders nobody is making"
      endpoint="/api/manufacturing/work-orders/uncovered/"
      params={[]}
      rows={(data) => data.map((row) => ({ ...row, id: Number(row.line) }))}
      columns={columns}
      empty="Every customer line has a run for all of it."
    />
  );
}
