import { money } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };
const draft = (row: Row) => !row.posted;

/**
 * What came back to stores from an issue: unused oil, a spare not fitted. It goes back on the shelf at what the
 * issue booked for it, and the cost centre is credited the same. A return made in error is issued again.
 */
export default function StoreReturnForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/store-returns/"
      back="/stores/issue-returns"
      backLabel="Returns to stores"
      newTitle="New return to stores"
      heading={(row) => String(row.number || "Return to stores")}
      state={(row) => (row.posted ? { label: "Posted", tone: "done" } : { label: "Draft", tone: "open" })}
      permissions={{ add: "inventory.add_storereturn", change: "inventory.change_storereturn", delete: "inventory.delete_storereturn" }}
      editable={draft}
      fields={[
        { key: "issue_number", label: "Issue", readOnly: true, existingOnly: true },
        { key: "return_date", label: "Date", kind: "date", hint: "Blank is today" },
        { key: "memo", label: "Memo", kind: "text", wide: true },
      ]}
      actions={[
        { label: "Post", path: "post", permission: "inventory.change_storereturn", when: draft, primary: true, done: "Back on the shelf" },
      ]}
      panels={[{
        title: "Lines", permission: "inventory.view_storereturnline", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as Row[]) ?? [],
        columns: [
          { key: "item_label", label: "Item" },
          { key: "quantity", label: "Quantity", kind: "quantity", width: "8rem" },
          { key: "posted_value", label: "Value", kind: "money", width: "9rem", render: (row) => (row.posted_value ? money(row.posted_value as string) : "") },
          { key: "notes", label: "Notes" },
        ],
        adder: { label: "Add a line", permission: "inventory.add_storereturnline", when: draft,
          url: () => "/api/inventory/store-return-lines/",
          fields: (record) => [
            { key: "issue_line", label: "Issued line", kind: "ref", ref: {
              endpoint: "/api/inventory/store-issue-lines/", permission: "inventory.view_storeissueline",
              query: { issue: String(record.issue) },
              label: (row) => `${String(row.item_label)} · ${String(row.quantity)} ${String(row.uom_code)}, ${String(row.returned)} back` } },
            { key: "quantity", label: "Quantity", kind: "decimal", hint: "In the item's stocking unit" },
            { key: "notes", label: "Notes", kind: "text" },
          ],
          body: (values, record) => ({ store_return: record.id, issue_line: values.issue_line, quantity: values.quantity,
            notes: values.notes }) },
        remover: { permission: "inventory.delete_storereturnline", when: draft,
          url: (row) => `/api/inventory/store-return-lines/${row.id}/` },
      }]}
    />
  );
}
