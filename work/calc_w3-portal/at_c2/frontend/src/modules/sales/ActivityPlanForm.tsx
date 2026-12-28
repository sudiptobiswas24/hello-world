import { RecordScreen } from "../../views/RecordScreen";
import { KINDS } from "./crmRefs";

/** A plan's steps: what is to be done, and how many days after the plan starts on a lead or an opportunity. */
export default function ActivityPlanForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/activity-plans/"
      back="/sales/activity-plans"
      backLabel="Activity plans"
      newTitle="New activity plan"
      heading={(row) => String(row.name ?? "")}
      state={(row) => (row.is_active ? { label: "In use", tone: "open" } : { label: "Retired", tone: "cancelled" })}
      permissions={{ add: "sales.add_activityplan", change: "sales.change_activityplan", delete: "sales.delete_activityplan" }}
      fields={[
        { key: "name", label: "Name" },
        { key: "is_active", label: "In use", kind: "bool", initial: true },
      ]}
      panels={[
        {
          title: "Steps", permission: "sales.view_activityplanstep", endpoint: "/api/sales/activity-plan-steps/",
          query: (row) => ({ plan: String(row.id) }),
          columns: [
            { key: "days_after", label: "Days after" },
            { key: "kind", label: "Kind", render: (row) => KINDS.find(([key]) => key === row.kind)?.[1] ?? String(row.kind) },
            { key: "summary", label: "What" },
          ],
          adder: { label: "Add a step", permission: "sales.add_activityplanstep", url: () => "/api/sales/activity-plan-steps/",
            fields: [
              { key: "kind", label: "Kind", kind: "choice", choices: KINDS, initial: "call" },
              { key: "summary", label: "What" },
              { key: "days_after", label: "Days after", kind: "integer", initial: "1" },
            ],
            body: (values, plan) => ({ ...values, plan: plan.id }) },
          remover: { permission: "sales.delete_activityplanstep", url: (row) => `/api/sales/activity-plan-steps/${String(row.id)}/` },
        },
      ]}
    />
  );
}
