import { quantity, rate } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

const PARAMS: ParamDef[] = [
  { key: "version", label: "Standard cost version", kind: "ref", required: true,
    ref: { endpoint: "/api/manufacturing/cost-versions/", permission: "manufacturing.view_costversion",
      label: (row) => `${String(row.code)} · ${String(row.name)}`, value: (row) => String(row.id) } },
  { key: "item", label: "Item", kind: "ref", required: true,
    ref: { endpoint: "/api/inventory/items/", permission: "inventory.view_item",
      label: (row) => `${String(row.sku)} · ${String(row.name)}`, value: (row) => String(row.id) } },
];

/**
 * Why a made item costs what it does in a standard cost version, one level down (costing.explain): so much of each
 * component a unit, at the version's rate, and its share of the whole after the conversion and the by-product
 * credit. Dearest first. A bought item has nothing beneath it.
 */
export default function WhyItCosts() {
  const columns: Column<Row>[] = [
    { key: "sku", label: "Made of" },
    { key: "quantity_per_unit", label: "A unit takes", kind: "quantity", render: (row) => quantity(row.quantity_per_unit as string, 6) },
    { key: "rate", label: "At", kind: "money", render: (row) => rate(row.rate as string) },
    { key: "cost_per_unit", label: "Cost a unit", kind: "money", render: (row) => rate(row.cost_per_unit as string) },
    { key: "share_percent", label: "Share", kind: "quantity",
      render: (row) => (row.share_percent == null ? "" : `${quantity(row.share_percent as string, 2)}%`) },
  ];
  return (
    <ReportView<Row, Row>
      title="Why it costs that"
      endpoint={(values) => (values.version && values.item
        ? `/api/manufacturing/cost-versions/${values.version}/explain/` : null)}
      params={PARAMS}
      send={(values) => ({ item: values.item })}
      rows={(data) => ((data.lines as Row[]) ?? []).map((line, index) => ({ ...line, id: index + 1 }))}
      above={(data) => (
        <p className="note" role="note">
          {data.bought
            ? `${String(data.sku)} is bought, at ${data.cost == null ? "no standard yet" : rate(data.cost as string)}: nothing is beneath it.`
            : `${String(data.sku)}: ${data.cost == null ? "not rolled up in this version" : rate(data.cost as string)} a unit`
              + (data.cost == null ? "" : ` (material ${rate(data.material as string)}, conversion ${rate(data.conversion as string)},`
                + ` less ${rate(data.byproduct_credit as string)} of by-product)`)}
        </p>
      )}
      columns={columns}
      waiting="Choose a version and an item."
      empty="Nothing beneath it."
    />
  );
}
