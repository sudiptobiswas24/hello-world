import { money } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { chosen, paymentPick } from "./payments";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };
/**
 * What gives the advance: paid out to the person chosen, and once Recovered by is chosen, against the account it
 * recovers into, as the advance's own check asks (review2).
 */
const givenBy = (value: Row) => paymentPick({
  direction: "disbursement", employee: chosen(value.employee),
  ...(value.component ? { recovered_by: String(value.component) } : {}),
});
const COMPONENT: FieldDef["pick"] = { endpoint: "/api/hr/pay-components/", permission: "hr.view_paycomponent", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/** An advance or loan: given by a payment out, recovered by the pay runs; the balance is worked out. */
export default function AdvanceForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/salary-advances/"
      back="/payroll/advances"
      backLabel="Advances and loans"
      newTitle="New advance or loan"
      heading={(row) => `Advance · ${String(row.amount ?? "")}`}
      permissions={{ add: "hr.add_salaryadvance", change: "hr.change_salaryadvance", delete: "hr.delete_salaryadvance" }}
      editable={(row) => !row.voided}
      state={(row) => (row.voided ? { label: "Voided", tone: "bad" } : { label: `Left ${money(row.balance as string)}`, tone: "info" })}
      actions={[
        { label: "Void", path: "void", permission: "hr.void_salaryadvance", danger: true, when: (row) => !row.voided,
          done: "Voided", fields: [{ key: "on_date", label: "Voided on", kind: "date" }] },
      ]}
      fields={(value) => [
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE },
        { key: "kind", label: "Kind", kind: "choice", choices: [["advance", "Salary advance"], ["loan", "Loan"]] },
        { key: "component", label: "Recovered by", kind: "pick", pick: COMPONENT },
        { key: "payment", label: "Paid by", kind: "pick", pick: givenBy(value), hint: "The posted payment out to them, once they are chosen" },
        { key: "amount", label: "Amount", kind: "money" },
        { key: "instalment", label: "Instalment", kind: "money" },
        { key: "recover_from", label: "Recover from", kind: "date" },
        { key: "note", label: "Note" },
      ]}
    />
  );
}
