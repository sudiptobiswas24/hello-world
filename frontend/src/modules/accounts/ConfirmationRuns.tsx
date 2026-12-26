import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const SIDES: Record<string, string> = { receivable: "Customers", payable: "Vendors" };

const columns: Column<Row>[] = [
  { key: "number", label: "Run", width: "10rem", sort: "number" },
  { key: "as_at", label: "As at", kind: "date", width: "8rem", sort: "as_at" },
  { key: "side", label: "Of", width: "8rem", render: (row) => SIDES[String(row.side)] ?? String(row.side) },
  { key: "letters", label: "Letters", kind: "quantity", width: "6rem" },
  { key: "answered", label: "Answered", kind: "quantity", width: "6rem" },
  { key: "note", label: "Note" },
];

/**
 * Balance confirmations: a run for a day writes each chosen customer or vendor a letter of its balance at the close of
 * that day, with the open documents behind it, kept as told. Each is printed or emailed, its reply recorded, and what
 * differs listed until cleared.
 */
export default function ConfirmationRuns() {
  return (
    <ListView<Row>
      title="Balance confirmations"
      noun={["run", "runs"]}
      endpoint="/api/accounting/balance-confirmation-runs/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/balance-confirmations/${row.id}`}
      create={{ href: "/accounts/balance-confirmations/new", permission: "accounting.add_balanceconfirmationrun" }}
      searchHint="Run number or note"
      facets={[
        { label: "Customers", params: { side: "receivable" } },
        { label: "Vendors", params: { side: "payable" } },
      ]}
    />
  );
}
