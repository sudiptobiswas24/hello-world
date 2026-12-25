import { money } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { paymentPick } from "./payments";

type Row = Record<string, unknown>;
type Transfer = { id: number; employee: string; holder: string; amount: string; returned: boolean };

/** What pays the file: money paid out against net pay payable of the file's total, applied to nothing yet (review2). */
const paidBy = (record: Row) => paymentPick({ direction: "disbursement", net_pay: "true", paying: String(record.id) });
/** What brings a transfer back: received against net pay payable from someone on the file, of their transfer. */
const receivedBack = (record: Row) => paymentPick({ direction: "receipt", net_pay: "true", returning: String(record.id) });

/**
 * One run's bank file: what was sent to the bank, the one payment out that paid it, and a transfer
 * the bank sent back, which unpays that slip alone. Paying and returning are the ledger's side
 * (hr.post_payrun), as the server asks; whoever works the payroll out writes the file.
 */
export default function SalaryFileForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/salary-files/"
      back="/payroll/salary-files"
      backLabel="Bank files"
      newTitle="Bank file"
      heading={(row) => `Bank file ${String(row.number ?? "")}`}
      // Its real state, from the server (review RP6): a voided payment paid nobody, and this file is not paid again.
      state={(row) => (row.paid ? { label: "Paid", tone: "good" }
        : row.payment_voided ? { label: "Payment voided", tone: "bad" } : { label: "Not paid", tone: "warn" })}
      note={(row) => (row?.payment_voided
        ? "Not paid: the payment that paid this file was voided, so nobody on it is paid. Write the file again from the pay run."
        : null)}
      permissions={{ delete: "hr.delete_salarytransferfile" }}
      editable={() => false}
      fields={[
        { key: "narration", label: "Narration" },
        { key: "total", label: "Total", kind: "money" },
        { key: "paid_at", label: "Marked paid", kind: "date" },
      ]}
      links={[{ label: "CSV for the bank", href: (row) => `/api/hr/salary-files/${String(row.id)}/csv/`, same: true }]}
      actions={[
        { label: "Mark paid", path: "mark_paid", permission: "hr.post_payrun", primary: true, when: (row) => !row.payment,
          done: "Marked paid", fields: (record) => [{ key: "payment", label: "Paid by", kind: "pick", pick: paidBy(record) }] },
        { label: "Return a transfer", path: "return_transfer", permission: "hr.post_payrun", danger: true,
          when: (row) => Boolean(row.paid), done: "Returned",
          fields: (record) => [
            { key: "row", label: "Transfer", kind: "choice", choices: ((record.rows as Transfer[] | undefined) ?? [])
              .filter((row) => !row.returned).map((row) => [String(row.id), `${row.employee} · ${row.holder} · ${money(row.amount)}`]) },
            { key: "receipt", label: "Received back by", kind: "pick", pick: receivedBack(record) },
          ] },
      ]}
      panels={[{
        title: "Transfers", permission: "hr.view_salarytransfer", endpoint: "/api/hr/salary-files/", query: () => ({}),
        rows: (record) => (record.rows ?? []) as never,
        columns: [
          { key: "employee", label: "Employee", width: "8rem" },
          { key: "holder", label: "Account holder" },
          { key: "account_number", label: "Account", width: "11rem" },
          { key: "ifsc", label: "IFSC", width: "8rem" },
          { key: "amount", label: "Amount", kind: "money", width: "9rem" },
          { key: "returned", label: "Sent back", width: "7rem", render: (row) => (row.returned ? "Returned" : "") },
        ],
      }]}
    />
  );
}
