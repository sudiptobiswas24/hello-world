import { quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

/** An exact decimal string that is nought, read as text: amounts are never turned into floats here. */
const nothing = (value: unknown) => /^-?0*(\.0*)?$/.test(String(value ?? "0"));

const PARAMS: ParamDef[] = [
  { key: "item", label: "Fabric", kind: "ref", required: true,
    ref: { endpoint: "/api/inventory/items/", permission: "inventory.view_item",
      label: (row) => `${String(row.sku)} · ${String(row.name)}`, value: (row) => String(row.id) } },
  { key: "warehouse", label: "Store", kind: "ref", required: true,
    ref: { endpoint: "/api/inventory/warehouses/", permission: "inventory.view_warehouse",
      label: (row) => `${String(row.code)} · ${String(row.name)}`, value: (row) => String(row.id) } },
];

/**
 * How many metres of a fabric are on the shelf, roll by roll at each roll's own weight a metre (rolls.metres_on_hand):
 * the figure the cutting table asks for. Fabric with no roll behind it converts to no metres and is said apart.
 */
export default function FabricMetres() {
  const columns: Column<Row>[] = [
    { key: "lot", label: "Roll" },
    { key: "kilos", label: "Kg left", kind: "quantity", render: (row) => quantity(row.kilos as string, 3) },
    { key: "metres", label: "Metres left", kind: "quantity", render: (row) => quantity(row.metres as string, 2) },
  ];
  return (
    <ReportView<Row, Row>
      title="Fabric in metres"
      endpoint="/api/manufacturing/fabric-rolls/metres/"
      params={PARAMS}
      send={(values) => ({ item: values.item, warehouse: values.warehouse })}
      rows={(data) => ((data.rolls as Row[]) ?? []).map((roll, index) => ({ ...roll, id: index + 1 }))}
      above={(data) => (
        <p className="note" role="note">
          {`${quantity(data.metres as string, 2)} m on the shelf`}
          {!nothing(data.kilos_with_no_roll) && `, and ${quantity(data.kilos_with_no_roll as string, 3)} kg with no roll behind it, which is no metres at all`}
        </p>
      )}
      columns={columns}
      waiting="Choose a fabric and a store."
      empty="No roll of it is on that shelf."
    />
  );
}
