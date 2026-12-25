import { useSearchParams } from "react-router";

import { RecordPicker } from "../../forms/RecordPicker";
import { quantity } from "../../lib/format";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { type: string; label: string; unit: string; in: string; out: string; count: number; [key: string]: unknown }
interface Data { start: string; end: string; rows: Row[] }
interface Item { id: number; sku: string; name: string }

// A row a kind of movement and a stocking unit: kilogrammes are never added to nos (the 24 December drive, inv10).
const PARAMS: ParamDef[] = [
  { key: "start", label: "From", kind: "date", initial: "month-start", required: true },
  { key: "end", label: "To", kind: "date", initial: "today", required: true },
  { key: "warehouse", label: "Warehouse", kind: "ref",
    ref: { endpoint: "/api/inventory/warehouses/", permission: "inventory.view_warehouse",
      label: (row) => String(row.name || row.code), value: (row) => String(row.id) } },
];

/**
 * What moved in a window, by kind of movement: did nothing happen, or did a great deal happen twice. The item is
 * searched as typed, as every other item choice is: a select read one page of 500 items, and a plant's spares pass
 * that, so the summary could never be narrowed to an item past them (the round 2 review of inv10).
 */
export default function MovementSummary() {
  const [search, setSearch] = useSearchParams();
  const item = search.get("item");
  const choose = (id: number | null) => setSearch((current) => {
    const next = new URLSearchParams(current);
    if (id === null) next.delete("item");
    else next.set("item", String(id));
    return next;
  }, { replace: true });
  return (
    <>
      <div className="list-head">
        <label className="inline">Item{" "}
          <RecordPicker<Item> endpoint="/api/inventory/items/" value={item ? Number(item) : null}
            onChange={(id) => choose(id)} label={(row) => `${row.sku} · ${row.name}`} ariaLabel="Item"
            placeholder="All items" />
        </label>
      </div>
      <ReportView<Data, Row>
        title="Movement summary"
        endpoint="/api/inventory/stock-reports/movements/"
        params={PARAMS}
        send={(values) => ({ ...Object.fromEntries(Object.entries(values).filter(([, v]) => v)), item: item ?? undefined })}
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
    </>
  );
}
