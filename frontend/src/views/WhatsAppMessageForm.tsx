import { dateTime } from "../lib/format";
import { RecordScreen } from "./RecordScreen";

type Row = Record<string, unknown>;

const when = (key: string) => (row: Row) => dateTime(row[key] as string | null);

/**
 * One WhatsApp message as it was sent: to whom, about which record, what it said, and how far it got. A failed one may
 * be sent again once, by whoever may; the second try is the last.
 */
export default function WhatsAppMessageForm() {
  return (
    <RecordScreen
      endpoint="/api/core/whatsapp-messages/"
      back="/sales/whatsapp-messages"
      backLabel="WhatsApp messages"
      newTitle="WhatsApp message"
      heading={(row) => `${String(row.template_purpose ?? "")} · ${String(row.contact_name ?? "")}`}
      state={(row) => ({ label: String(row.status_label ?? ""), tone: row.status === "failed" ? "cancelled"
        : row.status === "read" || row.status === "delivered" ? "done" : "draft" })}
      permissions={{}}
      editable={() => false}
      fields={[
        { key: "party_name", label: "Customer", readOnly: true },
        { key: "contact_name", label: "To", readOnly: true },
        { key: "to_number", label: "Number", readOnly: true },
        { key: "record", label: "About", readOnly: true },
        { key: "said", label: "What it said", readOnly: true, wide: true },
        { key: "status_label", label: "Status", readOnly: true },
        { key: "failure", label: "Why it failed", readOnly: true, wide: true },
        { key: "made_at", label: "Made", readOnly: true, show: when("made_at") },
        { key: "made_by_name", label: "By", readOnly: true },
        { key: "accepted_at", label: "Taken by the provider", readOnly: true, show: when("accepted_at") },
        { key: "sent_at", label: "Sent", readOnly: true, show: when("sent_at") },
        { key: "delivered_at", label: "Delivered", readOnly: true, show: when("delivered_at") },
        { key: "read_at", label: "Read", readOnly: true, show: when("read_at") },
        { key: "failed_at", label: "Failed", readOnly: true, show: when("failed_at") },
        { key: "resend_of", label: "Sends again message", readOnly: true, show: (row) => (row.resend_of ? `#${String(row.resend_of)}` : "") },
        { key: "resent_as", label: "Sent again as", readOnly: true, show: (row) => (row.resent_as ? `#${String(row.resent_as)}` : "") },
      ]}
      links={[{ label: "Open what it is about", same: true, href: (row) => `/open/${String(row.record_kind)}/${String(row.object_id)}` }]}
      actions={[
        { label: "Send again", path: "resend", permission: "core.resend_whatsappmessage", primary: true,
          when: (row) => row.may_resend === true,
          done: "Sent again: the same words to the same number. It is not sent a third time.",
          then: (result) => `/sales/whatsapp-messages/${String(result.id)}` },
      ]}
    />
  );
}
