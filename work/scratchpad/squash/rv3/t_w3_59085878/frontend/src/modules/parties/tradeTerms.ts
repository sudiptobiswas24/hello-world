import { PORT, PORT_HINT } from "../gst/ports";
import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const none: [string, string] = ["", "—"];

/** How an order bills: the server's InvoicePolicy. */
export const BILLS: [string, string][] = [
  ["delivered", "What was delivered: an invoice a lorry"], ["ordered", "What was ordered: the whole order up front"],
];

export const INCOTERMS: [string, string][] = [
  none, ["EXW", "EXW: ex works"], ["FCA", "FCA: free carrier"], ["FOB", "FOB: free on board"],
  ["CFR", "CFR: cost and freight"], ["CIF", "CIF: cost, insurance and freight"], ["DAP", "DAP: delivered at place"],
  ["DDP", "DDP: delivered duty paid"],
];

/**
 * Freight terms in the words of whoever keeps them: the server holds one
 * set for both sides, and "they collect" on a sale is "we collect" on a
 * purchase.
 */
export function freightTerms(side: "sell" | "buy"): [string, string][] {
  return side === "sell"
    ? [none, ["ex_works", "Ex works: they collect"], ["for_destination", "FOR destination: we deliver, the freight is ours"],
      ["to_pay", "To pay: we send, they pay the transporter"],
      // We pay the transporter and bill the freight on the invoice, taxed as the goods (w2-sal).
      ["paid", "Paid: we pay the transporter and bill the freight"]]
    : [none, ["ex_works", "Ex works: we collect"], ["for_destination", "FOR destination: they deliver, the freight is theirs"],
      ["to_pay", "To pay: they send, we pay the transporter"],
      // The one list's fourth term on a purchase (O853): the vendor pays the transporter and bills the freight.
      ["paid", "Paid: they pay the transporter and bill us the freight"]];
}

const PAYMENT_TERMS: FieldDef["ref"] = {
  endpoint: "/api/core/payment-terms/", permission: "core.view_paymentterms", label: (row: Row) => String(row.name),
};

/**
 * What an order keeps of how it is paid and how its goods travel: taken
 * from the party's terms when the order is made, and the order's own from
 * then on, so a later change to the party does not rewrite it.
 */
export function orderTermFields(side: "sell" | "buy"): FieldDef[] {
  return [
    { key: "payment_terms", label: "Payment terms", kind: "ref", ref: PAYMENT_TERMS },
    { key: "freight_terms", label: "Freight", kind: "choice", choices: freightTerms(side),
      hint: side === "sell" ? "Fixed once anything has shipped" : "Fixed once anything has come in" },
    { key: "incoterm", label: "Incoterm", kind: "choice", choices: INCOTERMS },
    side === "sell"
      ? { key: "port_of_discharge", label: "Port of discharge", hint: "For an export: Jebel Ali" }
      : { key: "port_of_loading", label: "Port of loading", hint: "For an import: Shanghai" },
    // How it bills: one invoice a lorry, or the whole order up front (g100). Taken from the customer's terms.
    ...(side === "sell" ? [{ key: "invoice_policy", label: "Bills", kind: "choice", choices: BILLS,
      hint: "Fixed once anything is invoiced" } as FieldDef] : []),
    // Where in India an export leaves the plant for: its invoice does not post without it (O545).
    ...(side === "sell" ? [{ key: "port_address", label: "Leaves India from", kind: "pick", pick: PORT, hint: PORT_HINT,
      show: (row) => String(row.port_address_label || "—") } as FieldDef] : []),
  ];
}
