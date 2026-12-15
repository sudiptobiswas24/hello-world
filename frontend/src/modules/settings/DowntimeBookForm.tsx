import { RecordScreen } from "../../views/RecordScreen";

/**
 * A book of numbers set aside for when the server is down: issued here, printed on the paper the desk writes
 * from, and each leaf entered back on its invoice (Enter back from paper) or recorded here as spoiled (g117).
 */
export default function DowntimeBookForm() {
  return (
    <RecordScreen
      endpoint="/api/core/downtime-books/"
      createUrl="/api/core/downtime-books/issue/"
      back="/settings/downtime-books"
      backLabel="Downtime books"
      newTitle="Set aside a book of numbers"
      heading={(row) => `${String(row.first_number ?? "")} to ${String(row.last_number ?? "")}`}
      permissions={{ add: "core.issue_downtimebook", change: "core.issue_downtimebook" }}
      editable={() => false}
      fields={[
        { key: "count", label: "Numbers in the book", kind: "integer", initial: 50, newOnly: true,
          hint: "Enough for the longest outage the plant plans for: a second book is issued as easily" },
        { key: "note", label: "Kept where", wide: true, hint: "Where the paper book is, and who holds it" },
        { key: "first_number", label: "From", readOnly: true, existingOnly: true },
        { key: "last_number", label: "To", readOnly: true, existingOnly: true },
        { key: "issued_by", label: "Set aside by", readOnly: true, existingOnly: true },
        { key: "entered_back", label: "Entered back", readOnly: true, existingOnly: true, wide: true,
          show: (row) => ((row.entered_back as string[]).join(", ") || "None yet") },
        { key: "spoiled", label: "Spoiled", readOnly: true, existingOnly: true, wide: true,
          show: (row) => ((row.spoiled as { number: string; reason: string }[]).map((leaf) => `${leaf.number} (${leaf.reason})`)
            .join(", ") || "None") },
      ]}
      actions={[
        { label: "Record a spoiled leaf", path: "spoil", permission: "sales.post_invoice", done: "Spoiled leaf recorded",
          fields: [
            { key: "number", label: "Number on the leaf" },
            { key: "on_date", label: "Spoiled on", kind: "date" },
            { key: "reason", label: "How it was spoiled" },
          ] },
      ]}
    />
  );
}
