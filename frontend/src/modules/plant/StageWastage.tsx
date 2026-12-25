import { money, quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { useAccess } from "../../auth/me";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: string };

const blank = (value: unknown, places: number) => (value === null || value === undefined ? "" : quantity(value as string, places));
const percent = (value: unknown) => (value === null || value === undefined ? "" : `${quantity(value as string, 2)}%`);
const rupees = (value: unknown) => (value === null || value === undefined ? "" : money(value as string));

/**
 * What each stage lost over the days against what its specifications allow, in kilogrammes and in what the runs
 * booked it at. What came off a stage is its good and its spoiled; the norm is the specification's waste "of what is
 * fed in", weighted by what each run put through. The rupees are shown to those who may see what stock is worth.
 */
export default function StageWastage() {
  const { can } = useAccess();
  const value = can("inventory.view_stock_value");
  const columns: Column<Row>[] = [
    { key: "stage_name", label: "Stage", render: (row) => `${String(row.stage_name)}${row.section ? ` · ${String(row.section)}` : ""}` },
    { key: "through_kg", label: "Came off (kg)", kind: "quantity", width: "9rem", render: (row) => blank(row.through_kg, 3) },
    { key: "lost_kg", label: "Lost (kg)", kind: "quantity", width: "8rem", render: (row) => blank(row.lost_kg, 3) },
    { key: "lost_percent", label: "Lost", kind: "quantity", width: "6rem", render: (row) => percent(row.lost_percent) },
    { key: "norm_percent", label: "Norm", kind: "quantity", width: "6rem", render: (row) => percent(row.norm_percent) },
    { key: "allowed_kg", label: "Allowed (kg)", kind: "quantity", width: "8rem", render: (row) => blank(row.allowed_kg, 3) },
    { key: "over_kg", label: "Over (kg)", kind: "quantity", width: "8rem", render: (row) => blank(row.over_kg, 3) },
    ...(value ? [
      { key: "lost_value", label: "Lost (₹)", kind: "money", width: "9rem", render: (row: Row) => rupees(row.lost_value) },
      { key: "over_value", label: "Over (₹)", kind: "money", width: "9rem", render: (row: Row) => rupees(row.over_value) },
    ] as Column<Row>[] : []),
  ];
  return (
    <ReportView<Row[], Row>
      title="Wastage by stage"
      endpoint="/api/manufacturing/work-centres/stage-wastage/"
      params={[
        { key: "start", label: "From", kind: "date", initial: "-7", required: true },
        { key: "end", label: "To", kind: "date", initial: "-1", required: true },
      ]}
      rows={(data) => data}
      columns={columns}
      empty="Nothing came off any stage in these days."
    />
  );
}
