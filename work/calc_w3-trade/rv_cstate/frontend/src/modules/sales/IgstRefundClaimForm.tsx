import { aboveZero } from "../../lib/decimal";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { CHARGED_TO, CLAIM_STATUS, CLAIM_TONES, MONEY_IN, SHIPPING_BILL } from "./exportRefs";

type Row = Record<string, unknown>;

const draft = (row: Row) => row.status === "draft";
const lodged = (row: Row) => row.status === "lodged";

/** The claim's own lines, to say which shipping bill a refund was paid on. */
const lineOf = (claim: Row): FieldDef["ref"] => ({
  endpoint: "/api/sales/igst-refund-claim-lines/", permission: "sales.view_igstrefundclaimline",
  query: { claim: String(claim.id) },
  label: (row: Row) => `${String(row.sb_number)} · ${String(row.port_code)} · ${String(row.left)} to come`,
});

/**
 * An IGST refund claim: the shipping bills of exports made on payment of IGST (CGST rule 96: the shipping bill is
 * the claim), each with the IGST its invoice moved to the refund receivable. Lodged, it is numbered and fixed; the
 * refunds customs pay are booked against its lines, what they reject is written off, and either booked wrong is
 * reversed. Void while none stands.
 */
export default function IgstRefundClaimForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/igst-refund-claims/"
      back="/sales/igst-refunds"
      backLabel="IGST refund claims"
      newTitle="New IGST refund claim"
      heading={(row) => String(row.number || "Draft refund claim")}
      state={(row) => ({ label: CLAIM_STATUS[String(row.status)] ?? String(row.status), tone: CLAIM_TONES[String(row.status)] ?? "draft" })}
      permissions={{ add: "sales.add_igstrefundclaim", change: "sales.change_igstrefundclaim", delete: "sales.delete_igstrefundclaim" }}
      editable={draft}
      deletable={draft}
      fields={[
        { key: "claim_date", label: "Claim date", kind: "date", hint: "The day it is lodged" },
        { key: "note", label: "Reference", hint: "The port's or ICEGATE's reference, if any" },
        { key: "total", label: "IGST claimed", kind: "money", readOnly: true, existingOnly: true },
        { key: "received", label: "Refunded", kind: "money", readOnly: true, existingOnly: true },
        { key: "written_off", label: "Written off", kind: "money", readOnly: true, existingOnly: true },
        { key: "left", label: "Still to come", kind: "money", readOnly: true, existingOnly: true },
        { key: "account_name", label: "Refund receivable", readOnly: true, existingOnly: true, show: (row) => String(row.account_name || "—") },
        { key: "void_reason", label: "Voided because", readOnly: true, existingOnly: true,
          show: (row) => (row.voided_on ? `${String(row.void_reason)} (${String(row.voided_on)})` : "—") },
      ]}
      actions={[
        { label: "Lodge", path: "lodge", permission: "sales.lodge_igstrefundclaim", primary: true,
          when: (row) => draft(row) && aboveZero(String(row.total ?? "0")), done: (row) => `${String(row.number)} lodged` },
        { label: "Void", path: "void", permission: "sales.lodge_igstrefundclaim", danger: true,
          when: (row) => row.status !== "void",
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "date", label: "Voided on", kind: "date" }],
          done: "Claim voided" },
        { label: "Write off", url: () => "/api/sales/igst-refund-receipts/write_off/", path: "write-off",
          permission: "sales.add_igstrefundreceipt", when: (row) => lodged(row) && aboveZero(String(row.left ?? "0")),
          fields: (row) => [
            { key: "line", label: "On shipping bill", kind: "ref", ref: lineOf(row) },
            { key: "amount", label: "Amount", kind: "money", hint: "Blank: all it has left to come" },
            { key: "account", label: "Charged to", kind: "ref", ref: CHARGED_TO },
            { key: "date", label: "Written off on", kind: "date" },
            { key: "reason", label: "Why customs did not refund it", kind: "textarea" },
          ],
          body: (values) => values, done: "Written off" },
      ]}
      panels={[
        {
          title: "Shipping bills", permission: "sales.view_igstrefundclaimline", endpoint: "/api/sales/igst-refund-claim-lines/",
          query: (row) => ({ claim: String(row.id) }), href: (line) => `/sales/exports/${String(line.invoice)}`,
          columns: [
            { key: "sb_number", label: "Shipping bill" }, { key: "sb_date", label: "Date", kind: "date" },
            { key: "port_code", label: "Port" }, { key: "invoice_number", label: "Invoice" },
            { key: "igst", label: "IGST claimed", kind: "money" },
            { key: "igst_now", label: "Claimed back now", kind: "money" },
            { key: "received", label: "Refunded", kind: "money" }, { key: "written_off", label: "Written off", kind: "money" },
            { key: "left", label: "To come", kind: "money" },
          ],
          adder: { label: "Add a shipping bill", permission: "sales.add_igstrefundclaimline",
            url: () => "/api/sales/igst-refund-claim-lines/", when: draft,
            fields: [{ key: "shipping_bill", label: "Shipping bill", kind: "pick", pick: SHIPPING_BILL }],
            body: (values, row) => ({ ...values, claim: row.id }) },
          remover: { permission: "sales.delete_igstrefundclaimline",
            url: (line) => `/api/sales/igst-refund-claim-lines/${String(line.id)}/`, when: draft },
        },
        {
          title: "Refunds received and written off", permission: "sales.view_igstrefundreceipt", endpoint: "/api/sales/igst-refund-receipts/",
          query: (row) => ({ line__claim: String(row.id) }),
          columns: [
            { key: "date", label: "Date", kind: "date" }, { key: "sb_number", label: "Shipping bill" },
            { key: "kind", label: "", render: (row) => (row.kind === "written_off" ? `Written off: ${String(row.reason)}` : "Refunded") },
            { key: "amount", label: "Amount", kind: "money" }, { key: "bank_account_name", label: "Into or charged to" },
            { key: "reference", label: "Reference" },
            { key: "reversed", label: "", render: (row) => (row.reversed ? "Reversed" : "") },
          ],
          adder: { label: "Refund received", permission: "sales.add_igstrefundreceipt",
            url: () => "/api/sales/igst-refund-receipts/receive/", when: (row) => lodged(row) && aboveZero(String(row.left ?? "0")),
            fields: (row) => [
              { key: "line", label: "On shipping bill", kind: "ref", ref: lineOf(row) },
              { key: "amount", label: "Amount", kind: "money" },
              { key: "bank_account", label: "Into", kind: "ref", ref: MONEY_IN },
              { key: "date", label: "Received on", kind: "date" },
              { key: "reference", label: "Scroll or bank reference" },
            ],
            body: (values) => values },
          rowActions: [
            { label: "Reverse", permission: "sales.change_igstrefundreceipt",
              url: (receipt) => `/api/sales/igst-refund-receipts/${String(receipt.id)}/reverse/`,
              when: (receipt) => !receipt.reversed && receipt.kind !== "written_off", done: "Refund reversed",
              confirm: "Reverse this refund? Its entry is reversed today and the shipping bill owes it again." },
            { label: "Reverse", permission: "sales.change_igstrefundreceipt",
              url: (receipt) => `/api/sales/igst-refund-receipts/${String(receipt.id)}/reverse/`,
              when: (receipt) => !receipt.reversed && receipt.kind === "written_off", done: "Write-off reversed",
              confirm: "Reverse this write-off? Its entry is reversed today and the shipping bill has it to come again." },
          ],
        },
      ]}
    />
  );
}
