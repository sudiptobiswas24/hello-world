import { useAccess } from "../../auth/me";
import { positive } from "../../lib/decimal";
import { date, money } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { advanceSaid } from "./words";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };
/**
 * What can pay the settlement, as Pay checks it: money paid out to this employee, posted and applied to nothing,
 * against net pay payable. Pay offered every payment, receipts and drafts included (hr0).
 */
const paymentFor = (row: Row): FieldDef["pick"] => ({
  endpoint: "/api/accounting/payments/", permission: "accounting.view_payment",
  query: { direction: "disbursement", unapplied: "true", net_pay: "true", party: String(row.employee_party) },
  label: (payment: Row) => `${String(payment.number)} · ${money(payment.amount as string)} · ${date(payment.payment_date as string)}`,
});
/** Owed and not yet paid: the net is a money string, compared as one (never Number()). */
const owing = (row: Row) => !row.voided_at && !row.paid && positive(String(row.net ?? "0"));
export const REASONS: [string, string][] = [
  ["resignation", "Resignation"], ["retirement", "Retirement"], ["superannuation", "Superannuation"],
  ["termination", "Termination"], ["death", "Death"], ["disablement", "Disablement by accident or disease"],
];
export const NOTICE_BY: [string, string][] = [["", "No notice short"], ["employee", "The employee (resigned)"], ["employer", "The employer"]];

const figure = (key: string, label: string, kind: FieldDef["kind"] = "money"): FieldDef => ({ key, label, kind, readOnly: true, existingOnly: true });

/** A leaver's full-and-final settlement: worked out and posted as made, paid by a payment out, voided not edited. */
export default function SettlementForm() {
  const { can } = useAccess();
  // Paying staff is booked against what payroll owes them, which only whoever may post a journal entry books.
  const paysStaff = ["accounting.add_payment", "accounting.post_payment", "accounting.post_journalentry", "accounting.view_account"]
    .every((permission) => can(permission));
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
          when: owing, done: "Paid",
          fields: (row) => [{ key: "payment", label: "Paid by", kind: "pick", pick: paymentFor(row),
            hint: `A posted payment out to them against net pay payable, of ${money(row.net as string)}` }] },
        { label: "Void", path: "void", permission: "hr.void_fullandfinalsettlement", danger: true, when: (row) => !row.voided_at,
          done: "Voided", fields: [{ key: "on_date", label: "Voided on", kind: "date" }] },
      ]}
      links={[
        // Money paid, opened to them against net pay payable for the net: the payment Pay then offers.
        { label: "Make the payment", same: true, when: (row) => paysStaff && owing(row),
          href: (row) => `/purchasing/payments/new?${new URLSearchParams({
            employee: String(row.employee_party), counterpart_account: String(row.net_pay_account ?? ""), amount: String(row.net),
          }).toString()}` },
      ]}
      panels={[{
        title: "Advances and loans recovered", permission: "hr.view_fullandfinalsettlement", endpoint: "/api/hr/final-settlements/",
        query: () => ({}), rows: (record) => (record.recoveries as (Row & { id: number })[]) ?? [],
        columns: [{ key: "advance_label", label: "Advance", render: (row) => advanceSaid(row) },
          { key: "amount", label: "Recovered", kind: "money", width: "9rem" }],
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
