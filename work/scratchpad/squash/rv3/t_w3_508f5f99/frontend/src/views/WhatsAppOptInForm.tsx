import { today } from "../forms/fields";
import { date, dateTime } from "../lib/format";
import { RecordScreen, type FieldDef } from "./RecordScreen";

type Row = Record<string, unknown>;

const CONTACT: FieldDef["pick"] = {
  endpoint: "/api/core/contacts/", permission: "core.view_contact", query: { is_active: "true" },
  label: (row: Row) => `${String(row.full_name)} · ${String(row.party_name ?? "")}`,
  detail: (row: Row) => String(row.mobile || row.phone || ""),
};
const HOW: [string, string][] = [
  ["form", "Signed a form"], ["message", "Wrote to us on WhatsApp"], ["call", "On a call"], ["email", "By email"],
  ["in_person", "In person"],
];
const standing = (row: Row) => row.standing === true;

/**
 * One contact's agreement to WhatsApp messages: the number, the day, how, and where the proof is. It is their word as
 * given, so it is never edited or deleted; withdrawn on the day they say so, and a new one recorded if they agree again.
 */
export default function WhatsAppOptInForm() {
  return (
    <RecordScreen
      endpoint="/api/core/whatsapp-opt-ins/"
      back="/sales/whatsapp-opt-ins"
      backLabel="WhatsApp opt-ins"
      newTitle="New WhatsApp opt-in"
      heading={(row) => `${String(row.contact_name ?? "")} · ${String(row.party_name ?? "")}`}
      state={(row) => (standing(row) ? { label: "Standing", tone: "done" } : { label: "Withdrawn", tone: "cancelled" })}
      permissions={{ add: "core.add_whatsappoptin" }}
      editable={() => false}
      fields={[
        { key: "contact", label: "Contact", kind: "pick", pick: CONTACT, createOnly: true },
        { key: "mobile", label: "Number", createOnly: true, hint: "The number they agreed on, with its country's code: +91 98765 43210" },
        { key: "given_on", label: "Agreed on", kind: "date", createOnly: true, initial: today() },
        { key: "how", label: "How", kind: "choice", choices: HOW, createOnly: true, initial: "form" },
        { key: "evidence", label: "Proof kept", createOnly: true, wide: true, hint: "The form in the customer file, the mail of 3 March" },
        { key: "recorded_by", label: "Recorded by", readOnly: true, existingOnly: true,
          show: (row) => `${String(row.recorded_by ?? "")} · ${dateTime(row.created_at as string)}` },
        { key: "sent", label: "Messages sent", readOnly: true, existingOnly: true },
        { key: "withdrawn_on", label: "Withdrawn on", readOnly: true, existingOnly: true, show: (row) => date(row.withdrawn_on as string) },
        { key: "withdrawn_how_label", label: "Withdrawn how", readOnly: true, existingOnly: true },
        { key: "withdrawn_note", label: "What they said", readOnly: true, existingOnly: true },
        { key: "withdrawn_by_name", label: "Withdrawal recorded by", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Withdraw", path: "withdraw", permission: "core.withdraw_whatsappoptin", when: standing, danger: true,
          fields: [
            { key: "how", label: "How they said so", kind: "choice", choices: HOW, initial: "call" },
            { key: "on", label: "On", kind: "date", initial: today() },
            { key: "note", label: "What they said" },
          ],
          done: "Withdrawn: nothing more is sent to them." },
      ]}
    />
  );
}
