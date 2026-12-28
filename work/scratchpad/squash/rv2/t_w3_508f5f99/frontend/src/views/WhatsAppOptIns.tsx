import { date } from "../lib/format";
import { ListView, type Column } from "./ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "party_name", label: "Customer" },
  { key: "contact_name", label: "Contact" },
  { key: "mobile", label: "Number" },
  { key: "given_on", label: "Agreed on", sort: "given_on", render: (row) => date(row.given_on as string) },
  { key: "how_label", label: "How" },
  { key: "standing", label: "Standing", render: (row) => (row.standing ? "Yes" : `Withdrawn ${date(row.withdrawn_on as string)}`) },
];

/** Who agreed to WhatsApp messages, on which number, when and how: nothing is sent to anyone else. */
export default function WhatsAppOptIns() {
  return (
    <ListView<Row>
      title="WhatsApp opt-ins"
      noun={["opt-in", "opt-ins"]}
      endpoint="/api/core/whatsapp-opt-ins/"
      columns={columns}
      rowHref={(row) => `/sales/whatsapp-opt-ins/${row.id}`}
      searchHint="Contact, customer or number"
      facets={[{ label: "Standing", params: { standing: "true" } }, { label: "Withdrawn", params: { standing: "false" } }]}
      create={{ href: "/sales/whatsapp-opt-ins/new", permission: "core.add_whatsappoptin" }}
      emptyHint="No message goes to a contact who has not agreed: record here when and how they did."
    />
  );
}
