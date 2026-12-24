import { ListView, type Column } from "../../views/ListView";

interface Run { id: number; number: string; run_on: string; period_from: string; period_to: string;
  applied_at: string | null; withdrawn_at: string | null; in_force: boolean; [key: string]: unknown }

const columns: Column<Run>[] = [
  { key: "number", label: "Number", width: "9rem", sort: "number" },
  { key: "run_on", label: "Run on", kind: "date", width: "8rem", sort: "run_on" },
  { key: "period_from", label: "Consumption from", kind: "date", width: "10rem" },
  { key: "period_to", label: "To", kind: "date", width: "8rem" },
  { key: "in_force", label: "In force", width: "7rem", render: (row) => (row.in_force ? "Yes" : "") },
  { key: "withdrawn_at", label: "Withdrawn", kind: "date", width: "8rem" },
];

/** ABC by consumption value, XYZ by how steady it was: how often each item is counted. */
export default function Classifications() {
  return (
    <ListView<Run>
      title="ABC/XYZ classification"
      noun={["classification", "classifications"]}
      endpoint="/api/inventory/classification-runs/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/stores/classification/${row.id}`}
      searchHint="Number"
      create={{ href: "/stores/classification/new", permission: "inventory.add_classificationrun" }}
    />
  );
}
