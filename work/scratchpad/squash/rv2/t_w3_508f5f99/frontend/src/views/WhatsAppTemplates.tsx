import { ListView, type Column } from "./ListView";
import { RecordScreen } from "./RecordScreen";

type Row = Record<string, unknown> & { id: number };

const TEMPLATES = "/api/core/whatsapp-templates/";

const columns: Column<Row>[] = [
  { key: "purpose", label: "For", sort: "purpose" },
  { key: "name", label: "Name at WhatsApp", sort: "name" },
  { key: "language", label: "Language", width: "6rem" },
  { key: "places", label: "Places", width: "5rem" },
  { key: "active", label: "On", width: "4rem", render: (row) => (row.active ? "Yes" : "No") },
  { key: "sent", label: "Sent", width: "5rem" },
];

/** The WhatsApp templates as approved: what a rule may send to a customer's people. */
export default function WhatsAppTemplateList() {
  return (
    <ListView<Row> title="WhatsApp templates" endpoint={TEMPLATES} columns={columns}
      rowHref={(row) => `/settings/whatsapp-templates/${row.id}`}
      create={{ href: "/settings/whatsapp-templates/new", permission: "core.add_whatsapptemplate" }}
      noun={["template", "templates"]} searchHint="For, name, body"
      emptyHint="A template is what WhatsApp approved for starting a conversation: its name, language and body with places {{1}} to {{n}}." />
  );
}

const sent = (row: Record<string, unknown>) => Number(row.sent) > 0;

/**
 * One template, as WhatsApp approved it. Once sent, its name, language and body stay as they were, since its messages
 * said what it said: switch it off and make another.
 */
export function WhatsAppTemplateForm() {
  return (
    <RecordScreen
      endpoint={TEMPLATES}
      back="/settings/whatsapp-templates"
      backLabel="WhatsApp templates"
      newTitle="New WhatsApp template"
      heading={(row) => String(row.purpose ?? "")}
      state={(row) => (row.active ? { label: "on", tone: "posted" } : { label: "off", tone: "cancelled" })}
      permissions={{ add: "core.add_whatsapptemplate", change: "core.change_whatsapptemplate", delete: "core.delete_whatsapptemplate" }}
      deletable={(row) => !sent(row)}
      fields={[
        { key: "purpose", label: "For", hint: "What it is for, as people here say it: Invoice sent" },
        { key: "name", label: "Name at WhatsApp", createOnly: sent, hint: "Exactly as approved: invoice_sent" },
        { key: "language", label: "Language", initial: "en", createOnly: sent, hint: "As approved: en, en_US, hi" },
        { key: "body", label: "Body", kind: "textarea", wide: true, createOnly: sent,
          hint: "As approved, with its places {{1}}, {{2}}… A rule says what fills each." },
        { key: "active", label: "On", kind: "bool", initial: true },
        { key: "places", label: "Places", readOnly: true, existingOnly: true },
        { key: "sent", label: "Messages sent", readOnly: true, existingOnly: true },
      ]}
      note={(row) => (row && sent(row)
        ? <p className="muted">It has been sent: its name, language and body stay as they are. Switch it off and make another to change them.</p>
        : null)}
    />
  );
}
