import { money, rate } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { APPROVAL_FIELD, approveAction } from "./approval";
import { BIN, COST_CENTRE, DEPARTMENT, EMPLOYEE, EXPENSE_ACCOUNT, ITEM, LOT, WAREHOUSE } from "./refs";

type Row = Record<string, unknown> & { id: number };
const draft = (row: Row) => !row.posted;

/**
 * Stock off the shelf to a department, at what the shelf holds it at, charged to an expense under the cost centre
 * that consumed it. Posted, it does not change: what comes back is a return against it, at what this booked.
 */
export default function StoreIssueForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/store-issues/"
      back="/stores/issues"
      backLabel="Store issues"
      newTitle="New store issue"
      heading={(row) => String(row.number || "Store issue")}
      state={(row) => (row.posted ? { label: "Posted", tone: "done" } : { label: "Draft", tone: "open" })}
      permissions={{ add: "inventory.add_storeissue", change: "inventory.change_storeissue", delete: "inventory.delete_storeissue" }}
      editable={draft}
      fields={[
        { key: "issue_date", label: "Date", kind: "date" },
        { key: "warehouse", label: "Store", kind: "ref", ref: WAREHOUSE },
        { key: "department", label: "Department", kind: "ref", ref: DEPARTMENT },
        { key: "cost_centre", label: "Cost centre", kind: "ref", ref: COST_CENTRE, hint: "Blank takes the department's" },
        { key: "expense_account", label: "Charged to", kind: "pick", pick: EXPENSE_ACCOUNT },
        { key: "receiver", label: "Taken by", kind: "pick", pick: EMPLOYEE },
        { key: "machine", label: "Machine", kind: "text", hint: "Its code, where it is for one" },
        { key: "indent_number", label: "Indent", readOnly: true, existingOnly: true },
        { key: "memo", label: "Memo", kind: "text", wide: true },
        // A draft reads what posting it now would take, at what the shelf holds it at today.
        { key: "total_value", label: "Value", readOnly: true, existingOnly: true,
          show: (row) => (row.total_value === undefined || row.total_value === null ? ""
            : row.posted ? money(row.total_value as string) : `${money(row.total_value as string)} if posted now`) },
        // With no indent, past the company's limit: approved by somebody other than whoever wrote it (g105).
        APPROVAL_FIELD,
      ]}
      actions={[
        approveAction(draft),
        { label: "Post", path: "post", permission: "inventory.change_storeissue", when: draft, primary: true, done: "Posted" },
        { label: "Take some back", path: "return", permission: "inventory.add_storereturn", when: (row) => Boolean(row.posted),
          url: () => "/api/inventory/store-returns/", body: (_values, record) => ({ issue: record.id }),
          done: "A draft return is made", then: (made) => `/stores/issue-returns/${String(made.id)}` },
      ]}
      panels={[{
        title: "Lines", permission: "inventory.view_storeissueline", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as Row[]) ?? [],
        columns: [
          { key: "item_label", label: "Item" },
          { key: "lot_code", label: "Batch", width: "9rem" },
          { key: "quantity", label: "Quantity", kind: "quantity", width: "8rem" },
          { key: "uom_code", label: "Unit", width: "5rem" },
          { key: "returned", label: "Back", kind: "quantity", width: "7rem" },
          { key: "unit_cost", label: "At", kind: "money", width: "9rem", render: (row) => (row.unit_cost ? rate(row.unit_cost as string) : "") },
          { key: "posted_value", label: "Value", kind: "money", width: "9rem", render: (row) => (row.posted_value ? money(row.posted_value as string) : "") },
        ],
        adder: { label: "Add a line", permission: "inventory.add_storeissueline", when: draft,
          url: () => "/api/inventory/store-issue-lines/",
          fields: [
            { key: "item", label: "Item", kind: "pick", pick: ITEM },
            { key: "quantity", label: "Quantity", kind: "decimal" },
            { key: "lot", label: "Batch", kind: "pick", pick: LOT },
            { key: "bin", label: "Bin", kind: "ref", ref: BIN },
            { key: "notes", label: "Notes", kind: "text" },
          ],
          body: (values, record) => ({ issue: record.id, item: values.item, quantity: values.quantity,
            lot: values.lot || null, bin: values.bin || null, notes: values.notes }) },
        remover: { permission: "inventory.delete_storeissueline", when: draft,
          url: (row) => `/api/inventory/store-issue-lines/${row.id}/` },
      }]}
    />
  );
}
