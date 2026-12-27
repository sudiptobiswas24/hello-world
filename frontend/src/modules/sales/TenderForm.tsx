import { aboveZero } from "../../lib/decimal";
import { RecordScreen } from "../../views/RecordScreen";
import { CUSTOMER, ITEM } from "./extraRefs";
import { BANK, TENDER_STATUS, TENDER_TONES } from "./tenderRefs";

type Row = Record<string, unknown>;

const EMD_STATE: Record<string, string> = { "": "Not paid", paid: "Paid, with the customer", refunded: "Refunded", forfeited: "Forfeited" };
const decided = (row: Row) => row.status === "won" || row.status === "lost";

/**
 * A customer's tender: our bid (its lines) while it is prepared, the bids as opened with their ranks once it is
 * submitted, then won or lost. A win makes its draft order or its rate contract at the rates bid. The earnest
 * money deposit is paid, refunded or forfeited by accounts, each undone by reversal, the latest first.
 */
export default function TenderForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/tenders/"
      back="/sales/tenders"
      backLabel="Tenders"
      newTitle="New tender"
      heading={(row) => `${String(row.number ?? "")} · ${String(row.reference ?? "")}`}
      state={(row) => ({ label: TENDER_STATUS[String(row.status)] ?? String(row.status), tone: TENDER_TONES[String(row.status)] ?? "draft" })}
      permissions={{ add: "sales.add_tender", change: "sales.change_tender", delete: "sales.delete_tender" }}
      editable={(row) => !decided(row)}
      deletable={(row) => row.status === "open" && row.emd_state === ""}
      fields={[
        { key: "customer", label: "Customer", kind: "pick", pick: CUSTOMER, createOnly: (row) => row.status !== "open",
          show: (row) => String(row.customer_name ?? "") },
        { key: "reference", label: "Their tender", hint: "The customer's own tender number" },
        { key: "title", label: "For", wide: true },
        { key: "due_on", label: "Bids due", kind: "date" },
        { key: "emd_amount", label: "EMD asked", kind: "money", initial: "0", hint: "The earnest money deposit; nothing if none" },
        { key: "emd_state", label: "EMD", readOnly: true, existingOnly: true, show: (row) => EMD_STATE[String(row.emd_state ?? "")] },
        { key: "our_total", label: "Our bid", kind: "money", readOnly: true, existingOnly: true },
        { key: "our_rank", label: "Our rank", kind: "integer", existingOnly: true, hint: "1 for L1, once the bids are opened" },
        { key: "result_reason", label: "Why", readOnly: true, existingOnly: true, show: (row) => String(row.result_reason || "—") },
        { key: "sales_order_number", label: "Order made", readOnly: true, existingOnly: true, show: (row) => String(row.sales_order_number || "—") },
        { key: "rate_contract_code", label: "Rate contract made", readOnly: true, existingOnly: true, show: (row) => String(row.rate_contract_code || "—") },
        { key: "notes", label: "Notes", kind: "textarea", wide: true },
      ]}
      actions={[
        { label: "Submit", path: "submit", permission: "sales.change_tender", primary: true, when: (row) => row.status === "open",
          fields: [{ key: "on_date", label: "Submitted on", kind: "date" }], done: (row) => `${String(row.number)} submitted` },
        { label: "Reopen", path: "reopen", permission: "sales.change_tender", when: (row) => row.status === "submitted",
          done: (row) => `${String(row.number)} reopened` },
        { label: "Won", path: "record_result", permission: "sales.change_tender", primary: true, when: (row) => row.status === "submitted",
          fields: [{ key: "reason", label: "Why, if we were not L1", kind: "textarea" }, { key: "on_date", label: "Decided on", kind: "date" }],
          body: (values) => ({ ...values, won: true }), done: (row) => `${String(row.number)} won` },
        { label: "Lost", path: "lost", url: (row) => `/api/sales/tenders/${String(row.id)}/record_result/`, permission: "sales.change_tender", when: (row) => row.status === "submitted",
          fields: [{ key: "reason", label: "Why it was lost", kind: "textarea" }, { key: "on_date", label: "Decided on", kind: "date" }],
          body: (values) => ({ ...values, won: false }), done: (row) => `${String(row.number)} lost` },
        { label: "Undo result", path: "undo_result", permission: "sales.change_tender",
          when: (row) => decided(row) && !row.sales_order && !row.rate_contract, done: (row) => `${String(row.number)} back to submitted` },
        { label: "Make order", path: "make_order", permission: "sales.add_salesorder",
          when: (row) => row.status === "won" && !row.sales_order && !row.rate_contract,
          done: (row) => `${String(row.sales_order_number || "Order")} made`, then: (row) => `/sales/orders/${String(row.sales_order)}` },
        { label: "Make rate contract", path: "make_rate_contract", permission: "sales.add_pricelist",
          when: (row) => row.status === "won" && !row.sales_order && !row.rate_contract,
          fields: [{ key: "code", label: "Code" }, { key: "valid_from", label: "From", kind: "date" }, { key: "valid_to", label: "To", kind: "date" }],
          done: (row) => `${String(row.rate_contract_code)} made` },
        // Taking back deletes what it made, so it asks the permission to delete that (the server asks it too).
        // Only while the order is a draft, as the server takes it back (O850): a confirmed one is cancelled on its own.
        { label: "Take back the order", path: "take_back_what_it_made", permission: "sales.delete_salesorder",
          when: (row) => Boolean(row.sales_order) && row.sales_order_status === "draft",
          done: (row) => `${String(row.number)}: what it made is taken back` },
        { label: "Take back the rate contract", path: "take_back_rate_contract",
          url: (row) => `/api/sales/tenders/${String(row.id)}/take_back_what_it_made/`, permission: "sales.delete_pricelist",
          when: (row) => !row.sales_order && Boolean(row.rate_contract),
          done: (row) => `${String(row.number)}: what it made is taken back` },
        { label: "Pay EMD", path: "pay_emd", permission: "sales.move_emd",
          when: (row) => aboveZero(row.emd_amount as string | null) && row.emd_state === "",
          fields: [{ key: "bank_account", label: "Paid from", kind: "ref", ref: BANK }, { key: "on_date", label: "Paid on", kind: "date" }],
          done: "EMD paid" },
        { label: "Refund EMD", path: "refund_emd", permission: "sales.move_emd", when: (row) => row.emd_state === "paid",
          fields: [{ key: "bank_account", label: "Came back into", kind: "ref", ref: BANK }, { key: "on_date", label: "Refunded on", kind: "date" }],
          done: "EMD refunded" },
        { label: "Forfeit EMD", path: "forfeit_emd", permission: "sales.move_emd", danger: true, when: (row) => row.emd_state === "paid",
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "on_date", label: "Forfeited on", kind: "date" }],
          done: "EMD forfeited" },
        { label: "Undo EMD", path: "undo_emd", permission: "sales.move_emd", danger: true, when: (row) => row.emd_state !== "",
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "on_date", label: "Undone on", kind: "date" }],
          done: "EMD movement undone" },
      ]}
      panels={[
        {
          title: "Our bid", permission: "sales.view_tenderline", endpoint: "/api/sales/tender-lines/",
          query: (row) => ({ tender: String(row.id) }),
          columns: [
            { key: "item_name", label: "Item" }, { key: "quantity", label: "Quantity", kind: "quantity" },
            { key: "rate", label: "Rate", kind: "money" }, { key: "amount", label: "Amount", kind: "money" },
          ],
          adder: { label: "Add a line", permission: "sales.add_tenderline", url: () => "/api/sales/tender-lines/",
            when: (row) => row.status === "open",
            fields: [
              { key: "item", label: "Item", kind: "pick", pick: ITEM },
              { key: "quantity", label: "Quantity", kind: "decimal" },
              { key: "rate", label: "Rate", kind: "money" },
            ],
            body: (values, tender) => ({ ...values, tender: tender.id }) },
          remover: { permission: "sales.delete_tenderline", url: (line) => `/api/sales/tender-lines/${String(line.id)}/`,
            when: (row) => row.status === "open" },
        },
        {
          title: "Bids as opened", permission: "sales.view_tender", endpoint: "/api/sales/tenders/",
          query: () => ({}), rows: (row) => ((row.ranking as Row[] | undefined) ?? []).map((bid, index) => ({ ...bid, id: index + 1 })),
          columns: [
            { key: "rank", label: "Rank", render: (bid) => (bid.rank ? `L${String(bid.rank)}` : "—") },
            { key: "bidder", label: "Bidder" }, { key: "amount", label: "Amount", kind: "money" },
          ],
        },
        {
          title: "Other bidders", permission: "sales.view_tenderbid", endpoint: "/api/sales/tender-bids/",
          query: (row) => ({ tender: String(row.id) }),
          columns: [
            { key: "rank", label: "Rank", render: (bid) => (bid.rank ? `L${String(bid.rank)}` : "—") },
            { key: "bidder", label: "Bidder" }, { key: "amount", label: "Amount", kind: "money" }, { key: "note", label: "Note" },
          ],
          adder: { label: "Enter a bid", permission: "sales.add_tenderbid", url: () => "/api/sales/tender-bids/",
            when: (row) => row.status === "submitted",
            fields: [
              { key: "bidder", label: "Bidder" }, { key: "amount", label: "Amount", kind: "money" },
              { key: "rank", label: "Rank", kind: "integer", hint: "1 for L1" },
            ],
            body: (values, tender) => ({ ...values, tender: tender.id }) },
          remover: { permission: "sales.delete_tenderbid", url: (bid) => `/api/sales/tender-bids/${String(bid.id)}/`,
            when: (row) => row.status === "submitted" },
        },
        {
          title: "EMD", permission: "sales.view_emdmovement", endpoint: "/api/sales/emd-movements/",
          query: (row) => ({ tender: String(row.id) }),
          columns: [
            { key: "date", label: "Date", kind: "date" }, { key: "kind_label", label: "What" },
            { key: "amount", label: "Amount", kind: "money" }, { key: "bank_account_name", label: "Bank" },
            { key: "reversed_on", label: "Undone", render: (row) => (row.reversed_on ? `${String(row.reversed_on)}: ${String(row.undo_reason)}` : "") },
          ],
        },
      ]}
    />
  );
}
