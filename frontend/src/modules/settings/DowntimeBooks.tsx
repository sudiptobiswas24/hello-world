import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "first_number", label: "From", width: "12rem" },
  { key: "last_number", label: "To", width: "12rem" },
  { key: "entered_back", label: "Entered back", width: "9rem", render: (row) => String((row.entered_back as unknown[]).length) },
  { key: "spoiled", label: "Spoiled", width: "7rem", render: (row) => String((row.spoiled as unknown[]).length) },
  { key: "note", label: "Kept where" },
];

/** The books of numbers set aside for when the server is down (g117; RUNBOOK, "When the server is down"). */
export default function DowntimeBooks() {
  return (
    <ListView<Row>
      title="Downtime books"
      noun={["book", "books"]}
      endpoint="/api/core/downtime-books/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/settings/downtime-books/${row.id}`}
      searchHint="Where it is kept"
      create={{ href: "/settings/downtime-books/new", permission: "core.issue_downtimebook" }}
    />
  );
}
