import { dateTime } from "../lib/format";
import { ListView, type Column } from "./ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "made_at", label: "Made", sort: "made_at", width: "11rem", render: (row) => dateTime(row.made_at as string) },
  { key: "template_purpose", label: "Message" },
  { key: "party_name", label: "Customer" },
  { key: "contact_name", label: "To" },
  { key: "record", label: "About" },
  { key: "status_label", label: "Status" },
  { key: "failure", label: "Why it failed" },
];

/** Every WhatsApp message, with how far it got; those that failed are listed apart and may be sent again once. */
export default function WhatsAppMessages() {
  return (
    <ListView<Row>
      title="WhatsApp messages"
      noun={["message", "messages"]}
      endpoint="/api/core/whatsapp-messages/"
      columns={columns}
      rowHref={(row) => `/sales/whatsapp-messages/${row.id}`}
      searchHint="About, customer, contact, number"
      facets={[
        { label: "Failed", params: { status: "failed" } },
        { label: "Delivered", params: { status: "delivered" } },
        { label: "Read", params: { status: "read" } },
      ]}
      emptyHint="A rule sends a WhatsApp message when something happens to a record (Settings > Rules)."
    />
  );
}
