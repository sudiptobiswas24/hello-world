import { aboveZero } from "../../lib/decimal";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { INCENTIVE_STATUS, SCHEME, SCHEMES } from "./incentiveRefs";

type Row = Record<string, unknown>;

const FILED_UNDER_CHOICES: [string, string][] = [["", "No licence"], ["advance", "Advance Authorisation"], ["epcg", "EPCG"]];
const FILED_UNDER: Record<string, string> = { advance: "Advance Authorisation", epcg: "EPCG" };

const ENDPOINT = "/api/sales/export-invoices/";

/** The buyer's receipts, to apply against this invoice as the bank realised them. */
const receiptOf = (invoice: Row): FieldDef["pick"] => ({
  endpoint: "/api/accounting/payments/", permission: "accounting.view_payment",
  query: { party: String(invoice.customer), direction: "receipt", posted: "true" },
  label: (row: Row) => `${String(row.number)} · ${String(row.amount)} ${String(row.currency_code ?? "")}`,
  detail: (row: Row) => String(row.payment_date ?? ""),
});

/** What the invoice has applied already, for an eBRC that came after the money was applied. */
const appliedOn = (invoice: Row): FieldDef["ref"] => ({
  endpoint: "/api/sales/invoice-payments/", permission: "sales.view_invoicepayment",
  query: { invoice: String(invoice.id) },
  label: (row: Row) => `${String(row.payment_number ?? row.payment)} · ${String(row.amount)} on ${String(row.date ?? "")}`,
});

/**
 * One export: its shipping bill (customs' number, date and port, which GSTR-1 table 6A reports), the IGST paid on
 * it moved off the buyer and claimed back from customs, the money realised with each eBRC and the exchange
 * difference it booked, and its packing list and certificate of origin to print.
 */
export default function ExportForm() {
  return (
    <RecordScreen
      endpoint={ENDPOINT}
      back="/sales/exports"
      backLabel="Export invoices"
      newTitle="Export invoice"
      heading={(row) => `${String(row.number ?? "")} · ${String(row.customer_name ?? "")}`}
      state={(row) => (aboveZero(String(row.days_overdue ?? "0")) ? { label: "Overdue", tone: "cancelled" }
        : aboveZero(String(row.outstanding ?? "0")) ? { label: "Owed", tone: "open" } : { label: "Realised", tone: "done" })}
      permissions={{}}
      editable={() => false}
      deletable={() => false}
      fields={[
        { key: "invoice_date", label: "Invoiced", kind: "date", readOnly: true },
        { key: "currency_code", label: "Currency", readOnly: true },
        { key: "total", label: "Invoice total", kind: "money", readOnly: true },
        { key: "igst", label: "IGST on it", kind: "money", readOnly: true, hint: "Paid by the plant and claimed back from customs" },
        { key: "igst_on_buyer", label: "IGST still on the buyer", kind: "money", readOnly: true,
          hint: "Posted before a refund account was named: Claim IGST back moves it. A supplementary debit note's stays: no shipping bill covers it" },
        { key: "billed", label: "Billed to the buyer", kind: "money", readOnly: true },
        { key: "realised", label: "Realised", kind: "money", readOnly: true },
        { key: "outstanding", label: "Still owed", kind: "money", readOnly: true },
        { key: "shipping_bill_text", label: "Shipping bill", readOnly: true, show: (row) => String(row.shipping_bill_text || "None yet") },
        { key: "shipped_on", label: "Shipped", kind: "date", readOnly: true,
          hint: "The shipping bill's date; the invoice's until one is recorded" },
        { key: "due_by", label: "Realise by", kind: "date", readOnly: true },
        { key: "period", label: "FEMA period", readOnly: true,
          show: (row) => `${String(row.period || "None set")}${row.period && !row.period_confirmed ? " (not yet confirmed)" : ""}` },
        { key: "days_overdue", label: "Days overdue", readOnly: true, show: (row) => String(row.days_overdue || "—") },
        { key: "ebrcs", label: "eBRCs", readOnly: true, show: (row) => String(row.ebrcs || "—") },
      ]}
      links={[
        { label: "Invoice", href: (row) => `/sales/invoices/${String(row.id)}`, same: true },
        { label: "Packing list", href: (row) => `${ENDPOINT}${String(row.id)}/packing_list/`, when: (row) => Boolean(row.moves_goods) },
        { label: "Certificate of origin", href: (row) => `${ENDPOINT}${String(row.id)}/certificate_of_origin/`, when: (row) => Boolean(row.moves_goods) },
      ]}
      actions={[
        { label: "Claim IGST back", url: () => "/api/sales/export-igst/claim/", path: "claim", permission: "sales.add_exportigst",
          // A supplementary debit note's IGST stays on the buyer: the server refuses to claim it (no shipping bill).
          when: (row) => aboveZero(String(row.igst_on_buyer ?? "0")) && !row.debits,
          fields: [{ key: "date", label: "Booked on", kind: "date" }],
          body: (values, row) => ({ invoice: row.id, date: values.date || null }),
          done: "IGST moved to the refund customs owe" },
        { label: "eBRC for money applied", url: () => "/api/sales/export-realisations/", path: "ebrc",
          permission: "sales.add_exportrealisation", when: (row) => aboveZero(String(row.realised ?? "0")),
          fields: (row) => [
            { key: "allocation", label: "Money applied", kind: "ref", ref: appliedOn(row) },
            { key: "ebrc_number", label: "eBRC number" },
            { key: "ebrc_date", label: "eBRC date", kind: "date" },
          ],
          done: (result) => `eBRC ${String(result.ebrc_number)} recorded` },
      ]}
      panels={[
        {
          title: "Shipping bill", permission: "sales.view_shippingbill", endpoint: "/api/sales/shipping-bills/",
          query: (row) => ({ invoice: String(row.id) }),
          columns: [
            { key: "sb_number", label: "Number" }, { key: "sb_date", label: "Date", kind: "date" },
            { key: "port_code", label: "Port" }, { key: "fob", label: "FOB", kind: "money" },
            { key: "fob_inr", label: "FOB in rupees", kind: "money" },
            { key: "filed_under", label: "Filed under", render: (bill) => FILED_UNDER[String(bill.filed_under)] ?? "" },
          ],
          adder: { label: "Record the shipping bill", permission: "sales.add_shippingbill",
            url: () => "/api/sales/shipping-bills/", when: (row) => !row.shipping_bill && Boolean(row.moves_goods),
            fields: [
              { key: "sb_number", label: "Shipping bill number", hint: "Its 3 to 7 digits" },
              { key: "sb_date", label: "Date", kind: "date" },
              { key: "port_code", label: "Port code", hint: "Six letters and digits, INNSA1" },
              { key: "fob", label: "FOB", kind: "money", hint: "In the invoice's currency, as customs assessed it" },
              { key: "customs_rate", label: "Customs exchange rate", kind: "decimal", places: 4 },
              { key: "filed_under", label: "Filed under", kind: "choice", choices: FILED_UNDER_CHOICES, initial: "" },
            ],
            body: (values, row) => ({ ...values, invoice: row.id }) },
          remover: { permission: "sales.delete_shippingbill", url: (bill) => `/api/sales/shipping-bills/${String(bill.id)}/` },
        },
        {
          title: "Export incentives", permission: "sales.view_exportincentive", endpoint: "/api/sales/export-incentives/",
          query: (row) => ({ shipping_bill__invoice: String(row.id) }), href: (row) => `/sales/export-incentives/${String(row.id)}`,
          columns: [
            { key: "scheme", label: "Scheme", render: (row) => SCHEME[String(row.scheme)] ?? String(row.scheme) },
            { key: "tariff_code", label: "Tariff line" }, { key: "booked_on", label: "Booked", kind: "date" },
            { key: "amount", label: "Booked", kind: "money" }, { key: "outstanding", label: "Outstanding", kind: "money" },
            { key: "status", label: "", render: (row) => INCENTIVE_STATUS[String(row.status)] ?? "" },
          ],
          adder: { label: "Book an incentive", permission: "sales.add_exportincentive",
            url: () => "/api/sales/export-incentives/", when: (row) => Boolean(row.shipping_bill),
            fields: [
              { key: "scheme", label: "Scheme", kind: "choice", choices: SCHEMES, initial: "rodtep" },
              { key: "quantity", label: "Quantity shipped", kind: "decimal", places: 3, hint: "Where the rate is capped a unit" },
              { key: "tariff_code", label: "Tariff line", hint: "Blank: the goods' HSN code" },
              { key: "fob_inr", label: "FOB claimed on", kind: "money", hint: "Blank: all of the bill's not yet claimed" },
              { key: "booked_on", label: "Booked on", kind: "date", hint: "The day it is booked in the accounts" },
            ],
            body: (values, row) => ({ ...values, shipping_bill: row.shipping_bill }) },
        },
        {
          title: "Realised", permission: "sales.view_exportrealisation", endpoint: "/api/sales/export-realisations/",
          query: (row) => ({ allocation__invoice: String(row.id) }),
          columns: [
            { key: "ebrc_number", label: "eBRC" }, { key: "ebrc_date", label: "eBRC date", kind: "date" },
            { key: "payment_number", label: "Receipt" }, { key: "applied_on", label: "Applied", kind: "date" },
            { key: "amount", label: "Amount", kind: "money" },
            { key: "exchange_difference", label: "Exchange gain", kind: "money" },
          ],
          adder: { label: "Realise", permission: "sales.add_exportrealisation",
            url: () => "/api/sales/export-realisations/realise/", when: (row) => aboveZero(String(row.outstanding ?? "0")),
            fields: (row) => [
              { key: "payment", label: "Receipt", kind: "pick", pick: receiptOf(row) },
              { key: "amount", label: "Amount realised", kind: "money", hint: "In the invoice's currency" },
              { key: "date", label: "Applied on", kind: "date" },
              { key: "ebrc_number", label: "eBRC number" },
              { key: "ebrc_date", label: "eBRC date", kind: "date" },
            ],
            body: (values, row) => ({ ...values, invoice: row.id }) },
          remover: { permission: "sales.delete_exportrealisation",
            url: (realised) => `/api/sales/export-realisations/${String(realised.id)}/` },
        },
        {
          title: "IGST claimed back", permission: "sales.view_exportigst", endpoint: "/api/sales/export-igst/",
          query: (row) => ({ invoice: String(row.id) }),
          columns: [
            { key: "date", label: "Date", kind: "date" },
            { key: "note_number", label: "Given back by", render: (row) => String(row.note_number || "Claimed") },
            { key: "amount", label: "In the invoice's currency", kind: "money" },
            { key: "base", label: "In rupees", kind: "money" },
          ],
        },
      ]}
    />
  );
}
