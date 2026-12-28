import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const COLUMNS: Column<Row>[] = [
  { key: "code", label: "Code", sort: "code", width: "8rem" },
  { key: "description", label: "What" },
  { key: "kind", label: "Kind", width: "9rem", render: (row) => (row.kind === "deferred" ? "Deferred income" : "Prepaid expense") },
  { key: "first_month", label: "From", kind: "date", sort: "first_month", width: "8rem" },
  { key: "months", label: "Months", width: "5rem" },
  { key: "amount", label: "Amount", kind: "money", width: "9rem" },
  { key: "released", label: "Released", kind: "money", width: "9rem" },
  { key: "status", label: "", width: "6rem", render: (row) => ({ draft: "Draft", running: "Running", voided: "Voided" } as Record<string, string>)[String(row.status)] ?? "" },
];

/** Paid or received once, released month by month: insurance, an AMC. Each month's release is a journal entry. */
export default function Prepaids() {
  return (
    <ListView<Row>
      title="Prepaid and deferred"
      noun={["schedule", "schedules"]}
      endpoint="/api/accounting/prepaid-schedules/"
      columns={COLUMNS}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/prepaids/${row.id}`}
      searchHint="Code or what"
      facets={[{ label: "Running", params: { status: "running" } }, { label: "Deferred income", params: { kind: "deferred" } }]}
      create={{ href: "/accounts/prepaids/new", permission: "accounting.add_prepaidschedule" }}
    />
  );
}
