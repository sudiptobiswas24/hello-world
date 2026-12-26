import { useParams } from "react-router";

import { useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { RelatedList } from "../../forms/Related";
import { date, isNegative, money } from "../../lib/format";
import { PartyForm } from "../parties/PartyForm";
import NewVendor from "./NewVendor";
import { PurchaseTerms } from "./PurchaseTerms";
import { vendorButtons } from "./smart";

/**
 * What the company owes the vendor, net: bills less debit notes and less what was paid ahead, in rupees at the rate
 * each posted at. Negative, the vendor owes the company (paid twice, or a debit note bigger than what was owed).
 */
function VendorBalance({ party }: { party: number }) {
  const { can } = useAccess();
  // Read as the server reads it: the purchasing reports' view of orders, and the bills' own.
  const may = can("purchasing.view_bill") && can("purchasing.view_purchaseorder");
  const read = useGet<{ vendor: string; balance: string }>("/api/purchasing/purchasing-reports/vendor-balance/",
    { vendor: String(party) }, may);
  if (!may) return null;
  const balance = read.data?.balance;
  return (
    <section className="related-list" aria-label="Balance">
      <h2>Balance</h2>
      <p>{balance === undefined ? "…" : isNegative(balance)
        ? <>They owe us <strong>{money(balance.replace(/^-/, ""))}</strong></>
        : <>We owe them <strong>{money(balance)}</strong></>}</p>
    </section>
  );
}

/** A vendor: who they are, what we buy on, what is on order from them and what we owe. Made in one form. */
export default function VendorForm() {
  const { id } = useParams();
  if (id === "new") return <NewVendor />;
  return (
    <PartyForm role="vendor" base="/purchasing/vendors" plural="Vendors" smart={(party) => vendorButtons(party.id)} related={(party) => (
      <>
        <VendorBalance party={party.id} />
        <PurchaseTerms party={party.id} />
        <RelatedList title="Open orders" endpoint="/api/purchasing/purchase-orders/" permission="purchasing.view_purchaseorder"
          query={{ vendor: party.id, status: "confirmed" }} href={(row) => `/purchasing/orders/${row.id}`}
          cells={(row) => [String(row.number), date(String(row.order_date)), money(String(row.total))]} />
        <RelatedList title="Bills not yet paid" endpoint="/api/purchasing/bills/" permission="purchasing.view_bill"
          query={{ vendor: party.id, open: "true" }} href={(row) => `/purchasing/bills/${row.id}`}
          cells={(row) => [String(row.number), date(String(row.due_date)), money(String(row.amount_due))]} />
      </>
    )} />
  );
}
