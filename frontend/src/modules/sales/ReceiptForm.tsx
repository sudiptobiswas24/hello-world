import { PaymentForm, type MoneyConfig } from "../money/PaymentForm";

const RECEIVED: MoneyConfig = {
  direction: "receipt", role: "customer", base: "/sales/receipts", plural: "Money received",
  noun: "receipt", dateLabel: "Received on", field: "invoice", documents: "/api/sales/invoices/",
  documentHref: (id) => `/sales/invoices/${id}`, allocations: "/api/sales/invoice-payments/", app: "sales",
  account: "receivable_account",
};

/**
 * Money a customer paid, and the invoices it settles; or money one of the staff paid back (a salary handed back, an
 * advance or a shortfall repaid), against the account it settles, recorded by whoever may post a journal entry.
 */
export default function ReceiptForm() {
  return <PaymentForm config={RECEIVED} />;
}
