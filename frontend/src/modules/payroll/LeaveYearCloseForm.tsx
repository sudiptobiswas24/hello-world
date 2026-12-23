import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const POLICY: FieldDef["ref"] = { endpoint: "/api/hr/leave-policies/", permission: "hr.view_leavepolicy", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/**
 * A leave year closed under one policy (O719): each person's balance on 31 December, what carried and what lapsed.
 * Made by closing the year; undone by reopening it, which the server refuses once the carry has been spent.
 */
export default function LeaveYearCloseForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/leave-year-closes/"
      back="/payroll/leave-year-closes"
      backLabel="Leave year ends"
      newTitle="Close a leave year"
      heading={(row) => `${String(row.policy_code ?? "")} ${String(row.year ?? "")}`}
      state={(row) => (row.reopened_at ? { label: "Reopened", tone: "draft" } : { label: "Closed", tone: "done" })}
      permissions={{ add: "hr.add_leaveyearclose" }}
      fields={[
        { key: "policy", label: "Policy", kind: "ref", ref: POLICY, createOnly: true },
        { key: "year", label: "Year", kind: "integer", createOnly: true, hint: "A year that has ended, with every request in it decided" },
      ]}
      panels={[{
        title: "Carried and lapsed", permission: "hr.view_leaveyearclose", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as (Row & { id: number })[]) ?? [],
        columns: [
          { key: "employee_name", label: "Employee" },
          { key: "entitled", label: "Entitled", kind: "quantity" },
          { key: "taken", label: "Taken", kind: "quantity" },
          { key: "balance", label: "Left", kind: "quantity" },
          { key: "carried", label: "Carried", kind: "quantity" },
          { key: "lapsed", label: "Lapsed", kind: "quantity" },
        ],
      }]}
      actions={[
        { label: "Reopen", path: "reopen", permission: "hr.reopen_leaveyearclose", danger: true, when: (row) => !row.reopened_at,
          done: "Reopened: each carry is back to what stood before the close" },
      ]}
    />
  );
}
