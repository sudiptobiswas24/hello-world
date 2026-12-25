import { useParams } from "react-router";

import { useAct } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { RelatedList } from "../../forms/Related";
import { date, money } from "../../lib/format";
import { PartyForm } from "../parties/PartyForm";
import NewCustomer from "./NewCustomer";
import { SalesTerms } from "./SalesTerms";
import { customerButtons } from "./smart";

/** One customer's statement, read or mailed to them, rather than everyone's or nobody's (g116). */
function Statement({ party }: { party: number }) {
  const { can } = useAccess();
  const act = useAct();
  if (!can("sales.view_invoice")) return null;
  return (
    <section className="sheet" aria-label="Statement">
      <h2>Statement</h2>
      <p>
        <a className="btn" href={`/api/sales/sales-reports/statement/?customer=${party}`} target="_blank" rel="noopener">Statement PDF</a>
        {can("sales.post_invoice") && (
          <button type="button" className="btn" disabled={act.pending}
            onClick={() => void act.run("POST", "/api/sales/sales-reports/send-statement/", { customer: party }, {
              done: (sent) => `Statement sent to ${(sent as { sent_to: string }).sent_to}`,
            })}>Email the statement</button>
        )}
      </p>
    </section>
  );
}

/** A customer: who they are, their terms, their open orders and what they owe. Made in one form. */
export default function CustomerForm() {
  const { id } = useParams();
  if (id === "new") return <NewCustomer />;
  return (
    <PartyForm role="customer" base="/sales/customers" plural="Customers" smart={(party) => customerButtons(party.id)} related={(party) => (
      <>
        <SalesTerms party={party.id} />
        <Statement party={party.id} />
        <RelatedList title="Open orders" endpoint="/api/sales/sales-orders/" permission="sales.view_salesorder"
          query={{ customer: party.id, status: "confirmed" }} href={(row) => `/sales/orders/${row.id}`}
          cells={(row) => [String(row.number), date(String(row.order_date)), money(String(row.total))]} />
        {/* What they agreed per item for a window: their rate contracts, which price their orders first. */}
        <RelatedList title="Rate contracts" endpoint="/api/sales/price-lists/" permission="sales.view_pricelist"
          query={{ customer: party.id }} href={(row) => `/sales/price-lists/${row.id}`}
          cells={(row) => [String(row.code), `${date(String(row.valid_from))} to ${date(String(row.valid_to))}`,
            row.is_active ? "In force" : "Inactive"]} />
        <RelatedList title="Invoices not yet paid" endpoint="/api/sales/invoices/" permission="sales.view_invoice"
          query={{ customer: party.id, open: "true" }} href={(row) => `/sales/invoices/${row.id}`}
          cells={(row) => [String(row.number), date(String(row.due_date)), money(String(row.amount_due))]} />
      </>
    )} />
  );
}
