import { quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };
type Ref = Record<string, unknown>;

/**
 * A forecast against the orders that came in for it, period by period (planning.coverage): what was expected, what
 * was ordered, what is left of the forecast and what came in above it, and how near the forecast was.
 */
export default function ForecastCoverage() {
  const columns: Column<Row>[] = [
    { key: "starts_on", label: "From", kind: "date", width: "8rem" },
    { key: "ends_on", label: "To", kind: "date", width: "8rem" },
    { key: "expected", label: "Expected", kind: "quantity", width: "9rem", render: (row) => quantity(row.expected as string) },
    { key: "ordered", label: "Ordered", kind: "quantity", width: "9rem", render: (row) => quantity(row.ordered as string) },
    { key: "unconsumed", label: "Not yet ordered", kind: "quantity", width: "9rem", render: (row) => quantity(row.unconsumed as string) },
    { key: "over_ordered", label: "Ordered above it", kind: "quantity", width: "9rem", render: (row) => quantity(row.over_ordered as string) },
    { key: "accuracy_percent", label: "Accuracy", kind: "quantity", width: "8rem",
      render: (row) => (row.accuracy_percent === null || row.accuracy_percent === undefined ? "" : `${quantity(row.accuracy_percent as string, 2)}%`) },
  ];
  return (
    <ReportView<Row[], Row>
      title="Forecast against orders"
      endpoint="/api/planning/forecasts/coverage/"
      params={[
        { key: "item", label: "Item", kind: "ref", required: true,
          ref: { endpoint: "/api/inventory/items/", permission: "inventory.view_item", value: (row: Ref) => String(row.id),
            label: (row: Ref) => `${String(row.sku)} · ${String(row.name)}` } },
        { key: "warehouse", label: "Warehouse", kind: "ref", required: true,
          ref: { endpoint: "/api/inventory/warehouses/", permission: "inventory.view_warehouse", value: (row: Ref) => String(row.id),
            label: (row: Ref) => `${String(row.code)} · ${String(row.name)}` } },
        { key: "on", label: "As planned on", kind: "date", initial: "today", required: true },
      ]}
      rows={(data) => data.map((row, index) => ({ ...row, id: index + 1 }))}
      columns={columns}
      empty="No forecast for that item and warehouse."
    />
  );
}
