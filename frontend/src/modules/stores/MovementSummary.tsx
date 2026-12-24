import { quantity } from "../../lib/format";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { type: string; label: string; unit: string; in: string; out: string; count: number; [key: string]: unknown }
interface Data { start: string; end: string; rows: Row[] }

// A row a kind of movement and a stocking unit: kilogrammes are never added to nos (the 24 December drive, inv10).
const PARAMS: ParamDef[] = [
  { key: "start", label: "From", kind: "date", initial: "month-start", required: true },
  { key: "end", label: "To", kind: "date", initial: "today", required: true },
  { key: "warehouse", label: "Warehouse", kind: "ref",
    ref: { endpoint: "/api/inventory/warehouses/", permission: "inventory.view_warehouse",
      label: (row) => String(row.name || row.code), value: (row) => String(row.id) } },
  { key: "item", label: "Item", kind: "ref",
    ref: { endpoint: "/api/inventory/items/", permission: "inventory.view_item",
      label: (row) => `${String(row.sku)} · ${String(row.name)}`, value: (row) => String(row.id) } },
];

/** What moved in a window, by kind of movement: did nothing happen, or did a great deal happen twice. */
export default function MovementSummary() {
  return (
    <ReportView<Data, Row>
      title="Movement summary"
      endpoint="/api/inventory/stock-reports/movements/"
      params={PARAMS}
      rows={(data) => data.rows.map((row) => ({ ...row, id: `${row.type}-${row.unit}` }))}
      columns={[
        { key: "label", label: "Kind" },
        { key: "unit", label: "Unit", width: "6rem" },
        { key: "count", label: "Movements", width: "8rem", render: (row) => String(row.count) },
        { key: "in", label: "In", kind: "quantity", render: (row) => quantity(row.in) },
        { key: "out", label: "Out", kind: "quantity", render: (row) => quantity(row.out) },
      ]}
      empty="Nothing moved in that window."
    />
  );
}
