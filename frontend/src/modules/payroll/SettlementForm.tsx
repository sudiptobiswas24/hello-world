import { date, money } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };
const PAYMENT: FieldDef["pick"] = { endpoint: "/api/accounting/payments/", permission: "accounting.view_payment", label: (row: Row) => `${String(row.number)} · ${money(row.amount as string)}` };
export const REASONS: [string, string][] = [
  ["resignation", "Resignation"], ["retirement", "Retirement"], ["superannuation", "Superannuation"],
  ["termination", "Termination"], ["death", "Death"], ["disablement", "Disablement by accident or disease"],
];
export const NOTICE_BY: [string, string][] = [["", "No notice short"], ["employee", "The employee (resigned)"], ["employer", "The employer"]];

const figure = (key: string, label: string, kind: FieldDef["kind"] = "money"): FieldDef => ({ key, label, kind, readOnly: true, existingOnly: true });

/** A leaver's full-and-final settlement: worked out and posted as made, paid by a payment out, voided not edited. */
export default function SettlementForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/final-settlements/"
      back="/payroll/final-settlements"
      backLabel="Full and final settlements"
      newTitle="New full and final settlement"
      heading={(row) => `Full and final · ${String(row.number ?? "")} ${String(row.name ?? "")}`}
      permissions={{ add: "hr.add_fullandfinalsettlement" }}
      editable={() => false}
      state={(row) => (row.voided_at ? { label: "Voided", tone: "bad" } : row.paid ? { label: `Paid by ${String(row.payment_number)}`, tone: "good" }
        : Number(row.days_late) > 0 ? { label: `${String(row.days_late)} days late`, tone: "bad" } : { label: `Due ${date(row.due_on as string)}`, tone: "info" })}
      note={(row) => (row ? <p>The last salary, {money(row.last_salary as string)}, is paid by the final pay run; this pays {money(row.net as string)} besides.</p>
        : <p>Work the figures out first under Payroll &gt; Settlement worksheet. Posting refuses until the last salary's run is posted.</p>)}
      actions={[
        { label: "Pay", path: "pay", permission: "hr.pay_fullandfinalsettlement", primary: true,
          when: (row) => !row.voided_at && !row.paid && Number(row.net) > 0, done: "Paid",
          fields: [{ key: "payment", label: "Paid by", kind: "pick", pick: PAYMENT, hint: "A posted payment out to them against net pay payable, of the net" }] },
        { label: "Void", path: "void", permission: "hr.void_fullandfinalsettlement", danger: true, when: (row) => !row.voided_at,
          done: "Voided", fields: [{ key: "on_date", label: "Voided on", kind: "date" }] },
      ]}
      panels={[{
        title: "Advances and loans recovered", permission: "hr.view_fullandfinalsettlement", endpoint: "/api/hr/final-settlements/",
        query: () => ({}), rows: (record) => (record.recoveries as (Row & { id: number })[]) ?? [],
        columns: [{ key: "advance_label", label: "Advance" }, { key: "amount", label: "Recovered", kind: "money", width: "9rem" }],
      }]}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true },
        { key: "reason", label: "Why they left", kind: "choice", choices: REASONS, createOnly: true },
        { key: "notice_required_days", label: "Notice required, days", kind: "integer", initial: 0, createOnly: true },
        { key: "notice_given_on", label: "Notice given on", kind: "date", createOnly: true },
        { key: "notice_by", label: "Notice given by", kind: "choice", choices: NOTICE_BY, createOnly: true },
        { key: "date", label: "Posted on", kind: "date", createOnly: true, hint: "Not before the leaving day" },
        { key: "memo", label: "Memo", createOnly: true },
        figure("left_on", "Left on", "date"), figure("due_on", "Due by", "date"), figure("wages", "A month's wages"),
        figure("leave_days", "Leave encashed, days", "decimal"), figure("leave_encashment", "Leave encashment"),
        figure("leave_exempt", "Of it exempt from tax"), figure("notice_short_days", "Notice short, days", "integer"),
        figure("notice_pay", "Notice pay"), figure("notice_owed", "Notice short, owed"), figure("notice_recovery", "Notice short, recovered"),
        figure("gratuity_years", "Gratuity years", "integer"), figure("gratuity", "Gratuity"),
        figure("bonus", "Bonus"), figure("bonus_accrued", "Bonus accrued"), figure("last_salary", "Last salary (its run)"),
        figure("taxable", "Taxable"), figure("tds", "Income tax deducted"), figure("net", "Net to pay"),
      ]}
    />
  );
}
