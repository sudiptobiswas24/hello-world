import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const COLUMNS: Column<Row>[] = [
  { key: "priority", label: "Order", sort: "priority", width: "5rem" },
  { key: "name", label: "Rule", sort: "name" },
  { key: "narration_contains", label: "Narration holds", width: "12rem" },
  { key: "amount_from", label: "From", kind: "money", width: "8rem" },
  { key: "amount_to", label: "To", kind: "money", width: "8rem" },
  { key: "account_name", label: "Proposes", render: (row) => String(row.account_name || row.party_name || "") },
  { key: "is_active", label: "", width: "6rem", render: (row) => (row.is_active ? "" : "Off") },
];

/** What a statement line's narration and amount say it probably is: proposed on the statement, done when accepted. */
export default function BankRules() {
  return (
    <ListView<Row>
      title="Bank rules"
      noun={["rule", "rules"]}
      endpoint="/api/accounting/bank-rules/"
      columns={COLUMNS}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/bank-rules/${row.id}`}
      searchHint="Name or narration"
      create={{ href: "/accounts/bank-rules/new", permission: "accounting.add_bankrule" }}
    />
  );
}
