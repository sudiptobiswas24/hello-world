import { date } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };
const COMPONENT: FieldDef["ref"] = { endpoint: "/api/hr/pay-components/", permission: "hr.view_paycomponent", query: { basis: "fixed", kind: "earning", revisable: "true" }, label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/**
 * A rise dated back into months already paid (O720): a new rate from its day, and each paid month's difference
 * owed as arrears on the next run, with the tax year it belongs to (section 89). Withdrawn before a run pays it.
 */
export default function PayRevisionForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/pay-revisions/"
      back="/payroll/pay-revisions"
      backLabel="Pay revisions"
      newTitle="New pay revision"
      heading={(row) => `${String(row.employee_name ?? "")} · ${String(row.component_code ?? "")} from ${date(row.effective_from as string)}`}
      state={(row) => (row.withdrawn_at ? { label: "Withdrawn", tone: "draft" } : { label: "Standing", tone: "done" })}
      permissions={{ add: "hr.add_payrevision" }}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true },
        // Saved, it reads its own code and name: the list offers only components with an open rate today, so one
        // whose rate has since ended read "#1" (review of hr10).
        { key: "component", label: "Component", kind: "ref", ref: COMPONENT, createOnly: true,
          show: (row) => `${String(row.component_code ?? "")} · ${String(row.component_name ?? "")}` },
        { key: "amount", label: "Revised amount", kind: "money", createOnly: true },
        { key: "effective_from", label: "Applies from", kind: "date", createOnly: true, hint: "A paid period's first day, or any later day" },
        { key: "replaced_amount", label: "Replaced", kind: "money", readOnly: true, existingOnly: true },
        { key: "note", label: "Note", wide: true, createOnly: true },
      ]}
      panels={[{
        title: "Arrears by month", permission: "hr.view_arrearsmonth", endpoint: "", query: () => ({}),
        rows: (record) => (record.months as (Row & { id: number })[]) ?? [],
        columns: [
          { key: "period_start", label: "Month", kind: "date" },
          { key: "paid", label: "Paid", kind: "money" },
          { key: "due", label: "Due", kind: "money" },
          { key: "arrears", label: "Arrears", kind: "money" },
          { key: "tax_year", label: "Tax year from" },
          { key: "received_in", label: "Received in year from" },
        ],
      }]}
      actions={[
        { label: "Withdraw", path: "withdraw", permission: "hr.withdraw_payrevision", danger: true, when: (row) => !row.withdrawn_at,
          done: "Withdrawn: the rate it replaced stands again, and no run pays its arrears" },
      ]}
    />
  );
}
