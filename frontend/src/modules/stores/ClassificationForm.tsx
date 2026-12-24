import { RecordScreen } from "../../views/RecordScreen";
import { REASON, WAREHOUSE } from "./refs";

type Row = Record<string, unknown> & { id: number };

/** A run: worked out as it is made, from the consumption in its period, and kept as it was. */
export default function ClassificationForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/classification-runs/"
      back="/stores/classification"
      backLabel="ABC/XYZ classification"
      newTitle="New classification"
      heading={(row) => String(row.number || "Classification")}
      state={(row) => (row.in_force ? { label: "in force", tone: "done" }
        : row.withdrawn_at ? { label: "withdrawn", tone: "draft" } : { label: "not applied", tone: "open" })}
      permissions={{ add: "inventory.add_classificationrun" }}
      editable={() => false}
      fields={[
        { key: "period_from", label: "Consumption from", kind: "date", createOnly: true },
        { key: "period_to", label: "To", kind: "date", createOnly: true },
        { key: "a_share", label: "A carries, per cent", kind: "decimal", initial: "80", createOnly: true },
        { key: "b_share", label: "A and B carry, per cent", kind: "decimal", initial: "95", createOnly: true },
        { key: "x_limit", label: "X up to variation", kind: "decimal", places: 4, initial: "0.5", createOnly: true },
        { key: "y_limit", label: "Y up to variation", kind: "decimal", places: 4, initial: "1.0", createOnly: true },
        { key: "days_a", label: "Count A every, days", kind: "decimal", places: 0, initial: "30", createOnly: true },
        { key: "days_b", label: "Count B every, days", kind: "decimal", places: 0, initial: "90", createOnly: true },
        { key: "days_c", label: "Count C every, days", kind: "decimal", places: 0, initial: "180", createOnly: true },
        { key: "z_halves", label: "Count Z items twice as often", kind: "bool", initial: true, createOnly: true },
        { key: "total_value", label: "Consumed, at cost", kind: "money", readOnly: true, existingOnly: true },
        { key: "withdrawn_reason", label: "Withdrawn because", kind: "text", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Apply", path: "apply", permission: "inventory.change_classificationrun", primary: true,
          when: (row) => !row.applied_at && !row.withdrawn_at, done: "In force" },
        { label: "Start a cycle count", permission: "inventory.add_stockcount", path: "start-count",
          url: () => "/api/inventory/classification-runs/start-count/", when: (row) => Boolean(row.in_force),
          done: "Count sheet raised", then: (result) => `/stores/counts/${String(result.id)}`,
          fields: [
            { key: "warehouse", label: "Warehouse", kind: "ref", ref: WAREHOUSE },
            { key: "reason", label: "Differences posted as", kind: "ref", ref: REASON },
            { key: "classes", label: "Classes", kind: "choice", choices: [["", "Everything due"], ["A", "A only"],
              ["AB", "A and B"]] },
          ] },
        { label: "Withdraw", path: "withdraw", permission: "inventory.change_classificationrun", danger: true,
          when: (row) => Boolean(row.applied_at) && !row.withdrawn_at, done: "Withdrawn",
          fields: [{ key: "reason", label: "Why", kind: "text" }] },
      ]}
      panels={[{
        title: "Items", permission: "inventory.view_classificationrun", endpoint: "", query: () => ({}),
        rows: (record) => (record.rows as Row[]) ?? [],
        columns: [
          { key: "rank", label: "Rank", width: "5rem", render: (row) => String(row.rank) },
          { key: "item_label", label: "Item" },
          { key: "consumption_quantity", label: "Used", kind: "quantity", width: "9rem" },
          { key: "consumption_value", label: "At cost", kind: "money", width: "10rem" },
          { key: "cumulative_share", label: "Running %", width: "8rem" },
          { key: "variation", label: "Variation", width: "8rem" },
          { key: "abc", label: "ABC", width: "5rem" },
          { key: "xyz", label: "XYZ", width: "5rem" },
        ],
      }]}
    />
  );
}
