import { date, money } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { MONEY_ACCOUNT } from "../purchasing/refs";

type Row = Record<string, unknown>;
type Transfer = { id: number; party: string; holder: string; amount: string; reference: string; returned: boolean; voided: boolean };

const MODES: [string, string][] = [["neft", "NEFT"], ["rtgs", "RTGS (2,00,000 and above)"]];

/** The draft payments out a file can pay: by transfer or not said, in rupees, on no file yet (bank_file_api payable). */
const PAYABLE: FieldDef["ref"] = {
  endpoint: "/api/accounting/vendor-transfer-files/payable/", permission: "accounting.view_vendortransferfile",
  label: (row: Row) => `${String(row.party)} · ${String(row.party_name)} · ${money(row.amount as string)} · ${date(row.payment_date as string)}`,
};

/** Where the bank's charges on a transfer sent back go: an expense account (the server refuses any other). */
const CHARGES: FieldDef["pick"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account", query: { account_type: "expense", is_active: "true" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};

/**
 * One vendor bank file: the draft payments it pays, each to the vendor's confirmed account, in the bank's bulk-upload
 * layout. Marked sent on its value date, every payment on it posts; until then it is deleted to change it, its payments
 * drafts again. A transfer the bank sends back is returned on the day, as a bounced cheque is: its payment voided and
 * the bills it paid owed again. Sending and returning move money (accounting.post_payment), as the server asks.
 */
export default function VendorFileForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/vendor-transfer-files/"
      back="/accounts/vendor-files"
      backLabel="Vendor bank files"
      newTitle="New vendor bank file"
      heading={(row) => `Bank file ${String(row.number ?? "")}`}
      state={(row) => (row.sent ? { label: "Sent", tone: "done" } : { label: "Not sent", tone: "draft" })}
      note={(row) => (row && !row.sent
        ? "Not sent: download the CSV, upload it to the bank, and mark it sent on the value date. Its payments post then."
        : null)}
      permissions={{ add: "accounting.add_vendortransferfile", delete: "accounting.delete_vendortransferfile" }}
      deletable={(row) => !row.sent}
      fields={[
        { key: "bank_account", label: "Paid from", kind: "pick", pick: MONEY_ACCOUNT, createOnly: true,
          hint: "The bank account the file is uploaded to; its number at the bank is the debit account",
          show: (row) => String(row.bank_account_name ?? "") },
        { key: "mode", label: "Mode", kind: "choice", choices: MODES, initial: "neft", createOnly: true },
        { key: "value_date", label: "Value date", kind: "date", createOnly: true, hint: "The day the bank is to pay" },
        { key: "narration", label: "Narration", createOnly: true, hint: "What the vendor's statement shows; empty is the company's name" },
        { key: "payments", label: "Payments", kind: "refs", ref: PAYABLE, newOnly: true, wide: true,
          hint: "Draft payments out through this account; each is paid to its vendor's confirmed account" },
        { key: "total", label: "Total", kind: "money", readOnly: true, existingOnly: true },
        { key: "returned_total", label: "Sent back", kind: "money", readOnly: true, existingOnly: true },
        { key: "sent_at", label: "Marked sent", kind: "date", readOnly: true, existingOnly: true },
      ]}
      links={[{ label: "CSV for the bank", href: (row) => `/api/accounting/vendor-transfer-files/${String(row.id)}/csv/` }]}
      actions={[
        { label: "Mark sent", path: "send", permission: "accounting.post_payment", primary: true, when: (row) => !row.sent,
          done: "Marked sent: its payments are posted" },
        { label: "Return a transfer", path: "return_transfer", permission: "accounting.post_payment", danger: true,
          when: (row) => Boolean(row.sent) && ((row.rows as Transfer[] | undefined) ?? []).some((t) => !t.voided),
          done: "Returned: its payment is voided",
          fields: (record) => [
            { key: "row", label: "Transfer", kind: "choice", choices: ((record.rows as Transfer[] | undefined) ?? [])
              .filter((row) => !row.voided)
              .map((row) => [String(row.id), `${row.reference} · ${row.party} · ${row.holder} · ${money(row.amount)}`]) },
            { key: "date", label: "Returned on", kind: "date" },
            { key: "charges", label: "Bank charges", kind: "money" },
            { key: "charges_account", label: "Charges to", kind: "pick", pick: CHARGES },
            { key: "reason", label: "Reason the bank gave" },
          ] },
      ]}
      panels={[{
        title: "Transfers", permission: "accounting.view_vendortransfer", endpoint: "/api/accounting/vendor-transfers/",
        query: () => ({}), rows: (record) => (record.rows ?? []) as never,
        href: (row) => `/purchasing/payments/${String(row.payment)}`,
        columns: [
          { key: "reference", label: "Reference", width: "11rem" },
          { key: "party", label: "Vendor", width: "7rem" },
          { key: "holder", label: "Account holder" },
          { key: "account_number", label: "Account", width: "11rem" },
          { key: "ifsc", label: "IFSC", width: "8rem" },
          { key: "amount", label: "Amount", kind: "money", width: "9rem" },
          { key: "returned", label: "Sent back", width: "8rem",
            render: (row) => (row.returned ? `Returned ${date(row.returned_on as string)}` : row.voided ? "Voided (recalled)" : "") },
        ],
      }]}
    />
  );
}
