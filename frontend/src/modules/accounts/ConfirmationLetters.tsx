import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const STATUS: Record<string, string> = { awaiting: "Awaiting reply", agreed: "Agreed", differs: "Differs" };

const columns: Column<Row>[] = [
  { key: "number", label: "Letter", width: "11rem", sort: "number" },
  { key: "as_at", label: "As at", kind: "date", width: "8rem" },
  { key: "party_code", label: "Party", width: "7rem" },
  { key: "party_name", label: "" },
  { key: "balance", label: "Balance as told", kind: "money", width: "10rem", sort: "balance" },
  { key: "their_balance", label: "Theirs", kind: "money", width: "10rem" },
  { key: "status", label: "Reply", width: "9rem", render: (row) => STATUS[String(row.status)] ?? String(row.status) },
];

/** Every balance confirmation letter, whichever run: what each told the party, and how they answered. */
export default function ConfirmationLetters() {
  return (
    <ListView<Row>
      title="Confirmation letters"
      noun={["letter", "letters"]}
      endpoint="/api/accounting/balance-confirmations/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/confirmation-letters/${row.id}`}
      searchHint="Letter number or party"
      facets={[
        { label: "Awaiting reply", params: { status: "awaiting" } },
        { label: "Differs", params: { status: "differs" } },
        { label: "Agreed", params: { status: "agreed" } },
      ]}
    />
  );
}
