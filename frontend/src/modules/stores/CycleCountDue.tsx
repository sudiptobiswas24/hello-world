import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { item: number; item_label: string; abc: string; xyz: string; interval_days: number;
  last_counted: string | null; due_on: string | null; days_overdue: number | null; [key: string]: unknown }

const PARAMS: ParamDef[] = [
  { key: "warehouse", label: "Warehouse", kind: "ref", required: true, ref: {
    endpoint: "/api/inventory/warehouses/", permission: "inventory.view_warehouse",
    label: (row) => String(row.name || row.code), value: (row) => String(row.id) } },
  { key: "on", label: "On", kind: "date", initial: "today" },
];

/** What is due to be counted, by its class's interval, under the classification in force. */
export default function CycleCountDue() {
  return (
    <ReportView<Row[], Row>
      title="Due for counting"
      endpoint="/api/inventory/classification-runs/due/"
      params={PARAMS}
      rows={(data) => data.map((row) => ({ ...row, id: row.item }))}
      columns={[
        { key: "item_label", label: "Item" },
        { key: "abc", label: "ABC", width: "5rem" },
        { key: "xyz", label: "XYZ", width: "5rem" },
        { key: "interval_days", label: "Every, days", width: "8rem", render: (row) => String(row.interval_days) },
        { key: "last_counted", label: "Last counted", kind: "date", width: "9rem" },
        { key: "due_on", label: "Due", kind: "date", width: "8rem" },
        { key: "days_overdue", label: "Days over", width: "7rem",
          render: (row) => (row.days_overdue == null ? "never counted" : String(row.days_overdue)) },
      ]}
      empty="Nothing here is due to be counted."
    />
  );
}
