import { date, money } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";

type Row = Record<string, unknown>;
type Item = { id: number; reference: string; amount: string; cleared_on: string | null };

const KIND: Record<string, string> = {
  document: "Open document", note: "Note owed back", on_account: "Paid on account", other: "Entries on no open document",
};

const items = (letter: Row) => (letter.reply_items as Item[] | undefined) ?? [];

/**
 * One party's balance confirmation letter: the balance at the close of the run's day with the open documents behind
 * it, as told and kept. Printed or emailed; their reply recorded (agreed, or differs with their figure and their list
 * of items), weighed against the balance as told, never the books as they read later (which are shown beside it);
 * each item cleared as it is dealt with. A reply recorded by mistake is withdrawn; a cleared item un-cleared.
 */
export default function ConfirmationForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/balance-confirmations/"
      back="/accounts/confirmation-letters"
      backLabel="Confirmation letters"
      newTitle="Confirmation letter"
      heading={(row) => `Letter ${String(row.number ?? "")} · ${String(row.party_name ?? "")}`}
      state={(row) => (row.status === "agreed" ? { label: "Agreed", tone: "good" }
        : row.status === "differs" ? { label: "Differs", tone: "bad" } : { label: "Awaiting reply", tone: "warn" })}
      note={(row) => (row && row.moved_since && row.moved_since !== "0.00"
        ? `Posted into ${date(row.as_at as string)} since the letter: the books read ${money(row.books_now as string)} for that `
          + `day now. The reply is weighed against ${money(row.balance as string)}, the balance the letter told.`
        : null)}
      permissions={{ delete: "accounting.delete_balanceconfirmation" }}
      deletable={(row) => !row.emailed_at && row.status === "awaiting"}
      fields={[
        { key: "run_number", label: "Run", readOnly: true },
        { key: "party", label: "Party", readOnly: true, show: (row) => `${String(row.party_code)} · ${String(row.party_name)}` },
        { key: "as_at", label: "As at", kind: "date", readOnly: true },
        { key: "balance", label: "Balance as told", kind: "money", readOnly: true },
        { key: "emailed_to", label: "Emailed to", readOnly: true },
        { key: "replied_on", label: "Replied on", kind: "date", readOnly: true },
        { key: "their_balance", label: "Their balance", kind: "money", readOnly: true },
        { key: "difference", label: "Difference", kind: "money", readOnly: true },
        { key: "unexplained", label: "Not explained by their items", kind: "money", readOnly: true },
        { key: "books_now", label: "The books for the day now", kind: "money", readOnly: true },
        { key: "reply_note", label: "Their note", readOnly: true, wide: true },
      ]}
      links={[{ label: "Letter (PDF)", href: (row) => `/api/accounting/balance-confirmations/${String(row.id)}/pdf/` }]}
      actions={[
        { label: "Email", path: "send", permission: "accounting.change_balanceconfirmation",
          done: (result) => `Emailed to ${String(result.sent_to)}`,
          fields: [
            { key: "to", label: "To", hint: "Empty: the party's own address" },
            { key: "subject", label: "Subject", hint: "Empty: the standard subject" },
            { key: "body", label: "Message", kind: "textarea", hint: "Empty: the standard message" },
          ] },
        { label: "Record reply", path: "reply", permission: "accounting.reply_balanceconfirmation", primary: true,
          when: (row) => row.status === "awaiting", done: "Reply recorded",
          fields: [
            { key: "agreed", label: "They agree", kind: "bool", initial: false },
            { key: "replied_on", label: "Replied on", kind: "date", hint: "Empty: today" },
            { key: "their_balance", label: "Their balance", kind: "decimal", places: 2, negative: true,
              hint: "Where they differ: the balance they say is owed, the same way round as ours" },
            { key: "note", label: "Their note", kind: "textarea" },
          ] },
        { label: "Clear an item", path: "clear_item", permission: "accounting.clear_replyitem",
          when: (row) => row.status === "differs" && items(row).some((item) => !item.cleared_on), done: "Cleared",
          fields: (letter) => [
            { key: "item", label: "Item", kind: "choice", choices: items(letter).filter((item) => !item.cleared_on)
              .map((item) => [String(item.id), `${item.reference} · ${money(item.amount)}`]) },
            { key: "date", label: "Cleared on", kind: "date", hint: "Empty: today" },
            { key: "note", label: "What was done", hint: "The bill posted, the payment shown them" },
          ] },
        { label: "Withdraw reply", path: "withdraw_reply", permission: "accounting.reply_balanceconfirmation", danger: true,
          when: (row) => row.status !== "awaiting", done: "Reply withdrawn" },
      ]}
      panels={[
        {
          title: "As the letter told it", permission: "accounting.view_balanceconfirmation",
          endpoint: "/api/accounting/balance-confirmations/", query: () => ({}), rows: (letter) => (letter.lines ?? []) as never,
          columns: [
            { key: "kind", label: "", width: "12rem", render: (row) => KIND[String(row.kind)] ?? String(row.kind) },
            { key: "reference", label: "Ours", width: "11rem" },
            { key: "their_reference", label: "Their ref.", width: "9rem" },
            { key: "date", label: "Dated", kind: "date", width: "8rem" },
            { key: "currency_code", label: "Currency", width: "5rem" },
            { key: "open_in_currency", label: "Open in its currency", kind: "money", width: "10rem" },
            { key: "amount", label: "Open", kind: "money", width: "10rem" },
          ],
        },
        {
          title: "Their items", permission: "accounting.view_replyitem", endpoint: "/api/accounting/reply-items/",
          query: (letter) => ({ confirmation: String(letter.id) }),
          columns: [
            { key: "reference", label: "Their ref.", width: "9rem" },
            { key: "date", label: "Dated", kind: "date", width: "8rem" },
            { key: "amount", label: "Amount", kind: "money", width: "10rem" },
            { key: "description", label: "What it is" },
            { key: "cleared_on", label: "Cleared", kind: "date", width: "8rem" },
            { key: "cleared_note", label: "What was done" },
          ],
          adder: {
            label: "Add their item", permission: "accounting.add_replyitem", url: () => "/api/accounting/reply-items/",
            when: (letter) => letter.status === "differs",
            fields: [
              { key: "reference", label: "Their ref." },
              { key: "date", label: "Dated", kind: "date" },
              { key: "amount", label: "Amount", kind: "decimal", places: 2, negative: true,
                hint: "What it makes their figure more than ours; less than nothing where it makes it less" },
              { key: "description", label: "What it is" },
            ],
            body: (values, letter) => ({ ...values, confirmation: letter.id }),
          },
          remover: { permission: "accounting.delete_replyitem", url: (row) => `/api/accounting/reply-items/${String(row.id)}/`,
            refused: (row) => (row.cleared_on ? "Cleared: un-clear it first" : "") },
          rowAction: { label: "Un-clear", permission: "accounting.clear_replyitem", done: "Un-cleared",
            url: (row) => `/api/accounting/reply-items/${String(row.id)}/unclear/`, when: (row) => Boolean(row.cleared_on) },
        },
      ]}
    />
  );
}
