import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "name", label: "Plan", sort: "name" },
  { key: "is_active", label: "In use", render: (row) => (row.is_active ? "Yes" : "No") },
];

/** The calls and visits a kind of lead or opportunity usually takes, each so many days after it starts. */
export default function ActivityPlans() {
  return (
    <ListView<Row>
      title="Activity plans"
      noun={["plan", "plans"]}
      endpoint="/api/sales/activity-plans/"
      columns={columns}
      facets={[{ label: "In use", params: { is_active: "true" } }, { label: "Retired", params: { is_active: "false" } }]}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/activity-plans/${row.id}`}
      searchHint="Name"
      create={{ href: "/sales/activity-plans/new", permission: "sales.add_activityplan" }}
    />
  );
}
