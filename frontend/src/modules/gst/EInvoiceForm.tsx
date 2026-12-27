import { dateTime } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { byHand, exchangesPanel, throughTheGsp, wayLabel } from "./portal";

type Row = Record<string, unknown>;

const INVOICE: FieldDef["pick"] = {
  endpoint: "/api/sales/invoices/", permission: "sales.view_invoice", query: { posted: "true" },
  label: (row: Row) => `${String(row.number)} · ${String(row.customer_name)}`,
};
const json = (value: unknown) => <pre className="payload">{JSON.stringify(value, null, 2)}</pre>;
const CANCEL_REASONS: [string, string][] = [["1", "Duplicate"], ["2", "Data entry mistake"], ["3", "Order cancelled"], ["4", "Others"]];
const registered = (row: Row) => Boolean(row.irn) && !row.cancelled_at;
/** Cancelled on the portal through the GSP, and the credit note that follows it still to be posted. */
const awaitingBooks = (row: Row) => Boolean(row.awaiting_books);

/**
 * An invoice's registration with the GST portal. Through the plant's GSP where one is set up: sent from here, and
 * every request and answer kept below. By hand otherwise, or on the day the GSP is down: the payload built here is
 * uploaded on the portal and its answer recorded. One invoice goes one way; the server refuses the other.
 */
export default function EInvoiceForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/e-invoices/"
      back="/accounts/e-invoices"
      backLabel="E-invoices"
      newTitle="New e-invoice"
      heading={(row) => String(row.invoice_number ?? "")}
      state={(row) => (row.cancelled_at ? { label: "Cancelled", tone: "draft" }
        : awaitingBooks(row) ? { label: "Cancelled on the portal", tone: "open" }
        : row.irn ? { label: "Registered", tone: "done" } : { label: "To register", tone: "open" })}
      permissions={{ add: "gst.add_einvoice", delete: "gst.delete_einvoice" }}
      editable={(row) => !row.irn}
      deletable={(row) => !row.irn && row.way !== "portal"}
      fields={[
        { key: "invoice", label: "Invoice", kind: "pick", pick: INVOICE, createOnly: true, show: (row) => String(row.invoice_number ?? "") },
        { key: "way", label: "How it went", readOnly: true, existingOnly: true, show: wayLabel },
        { key: "irn", label: "IRN", readOnly: true, existingOnly: true, wide: true },
        { key: "ack_number", label: "Acknowledgement number", readOnly: true, existingOnly: true },
        { key: "ack_date", label: "Acknowledged", readOnly: true, existingOnly: true, show: (row) => (row.ack_date ? dateTime(String(row.ack_date)) : "—") },
        { key: "cancelled_at", label: "Cancelled", readOnly: true, existingOnly: true, show: (row) => (row.cancelled_at ? dateTime(String(row.cancelled_at)) : "—") },
        { key: "warnings", label: "Warnings", readOnly: true, existingOnly: true, wide: true,
          show: (row) => ((row.warnings as string[] | undefined) ?? []).join(" ") || "None" },
        { key: "payload", label: "What is sent", readOnly: true, existingOnly: true, wide: true, show: (row) => json(row.payload) },
      ]}
      actions={[
        { label: "Register through the GSP", path: "register", permission: "gst.change_einvoice", primary: true,
          when: (row) => !row.irn && throughTheGsp(row), done: "Registered on the portal" },
        { label: "Record the portal's answer", path: "record", permission: "gst.change_einvoice",
          when: (row) => !row.irn && byHand(row), done: "Registration recorded", fields: [
            { key: "irn", label: "IRN", wide: true },
            { key: "ack_number", label: "Acknowledgement number" },
            { key: "ack_date", label: "Acknowledged at", hint: "YYYY-MM-DDTHH:MM, as the portal gave it" },
            { key: "signed_qr", label: "Signed QR", kind: "textarea", wide: true },
          ] },
        // As by hand, two people: the GST Officer cancels the IRN on the portal, and whoever posts invoices posts the
        // full credit note that follows it in the books.
        { label: "Cancel the IRN through the GSP", path: "cancel-on-portal", permission: "gst.change_einvoice", danger: true,
          when: (row) => registered(row) && row.way === "portal" && !awaitingBooks(row), done: "Cancelled on the portal",
          fields: [
            { key: "reason", label: "Why", kind: "choice", choices: CANCEL_REASONS },
            { key: "remarks", label: "Remarks", wide: true, hint: "The portal asks for one, up to 100 characters" },
          ] },
        { label: "Post the credit note for the cancelled IRN", path: "follow-cancellation", permission: "sales.post_invoice",
          danger: true, when: (row) => registered(row) && row.way === "portal" && awaitingBooks(row),
          done: "Cancelled; the credit note is posted" },
        { label: "Build the cancellation", path: "cancel", permission: "gst.change_einvoice", danger: true,
          when: (row) => registered(row) && row.way === "hand", done: "Built: upload it on the portal", fields: [
            { key: "reason", label: "Why", kind: "choice", choices: CANCEL_REASONS },
            { key: "remarks", label: "Remarks", wide: true },
          ] },
        { label: "Record the portal's cancellation", path: "record_cancellation", permission: "sales.post_invoice", danger: true,
          when: (row) => registered(row) && row.way === "hand" && Boolean(row.cancel_payload), done: "Cancelled; the credit note is posted",
          fields: [
            // Typed from the portal's answer and checked against this e-invoice's: another invoice's answer is refused.
            { key: "irn", label: "IRN the answer names", wide: true },
            { key: "cancelled_at", label: "Cancelled at", hint: "YYYY-MM-DDTHH:MM, the CancelDate the portal returned" },
          ] },
      ]}
      panels={[exchangesPanel("gst.view_einvoice")]}
    />
  );
}
