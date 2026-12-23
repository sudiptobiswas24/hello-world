import { RecordScreen } from "../../views/RecordScreen";
import { COST_CENTRE, DEPARTMENT, EMPLOYEE, EXPENSE_ACCOUNT, ITEM, WAREHOUSE } from "./refs";

type Row = Record<string, unknown> & { id: number };
const draft = (row: Row) => row.status === "draft";
const approved = (row: Row) => row.status === "approved";
const STATES: Record<string, { label: string; tone: "draft" | "open" | "done" }> = {
  draft: { label: "Draft", tone: "open" }, approved: { label: "Approved", tone: "open" },
  closed: { label: "Closed", tone: "done" }, cancelled: { label: "Cancelled", tone: "draft" },
};

/**
 * A department's request slip on stores. Its lines change only while it is a draft; approved, stores fill it from
 * the shelf (Fill from stock makes a draft issue) and the store's head passes what the shelf cannot cover to a
 * purchase requisition. Withdrawn back to a draft while nothing is issued; closed once something has been.
 */
export default function IndentForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/indents/"
      back="/stores/indents"
      backLabel="Indents"
      newTitle="New indent"
      heading={(row) => String(row.number || "Indent")}
      state={(row) => STATES[String(row.status)] ?? null}
      permissions={{ add: "inventory.add_indent", change: "inventory.change_indent", delete: "inventory.delete_indent" }}
      editable={draft}
      fields={[
        { key: "indent_date", label: "Date", kind: "date" },
        { key: "department", label: "Department", kind: "ref", ref: DEPARTMENT },
        { key: "cost_centre", label: "Cost centre", kind: "ref", ref: COST_CENTRE, hint: "Blank takes the department's" },
        { key: "warehouse", label: "Store", kind: "ref", ref: WAREHOUSE },
        { key: "expense_account", label: "Charged to", kind: "pick", pick: EXPENSE_ACCOUNT },
        { key: "requested_by", label: "Asked by", kind: "pick", pick: EMPLOYEE },
        { key: "machine", label: "Machine", kind: "text", hint: "Its code, where it is for one" },
        { key: "needed_by", label: "Needed by", kind: "date" },
        { key: "notes", label: "Notes", kind: "text", wide: true },
        { key: "approved_by_name", label: "Approved by", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Approve", path: "approve", permission: "inventory.approve_indent", when: draft, primary: true, done: "Approved" },
        { label: "Fill from stock", path: "fill", permission: "inventory.add_storeissue", when: approved, primary: true,
          done: "A draft issue is made", fields: [{ key: "receiver", label: "Taken by", kind: "pick", pick: EMPLOYEE }],
          then: (issue) => `/stores/issues/${String(issue.id)}` },
        { label: "Pass the rest to purchase", path: "pass", permission: "purchasing.add_purchaserequisition", when: approved,
          url: () => "/api/purchasing/requisitions/from-indent/", body: (_values, record) => ({ indent: record.id }),
          done: "A draft requisition is made", then: (requisition) => `/purchasing/requisitions/${String(requisition.id)}` },
        { label: "Withdraw approval", path: "withdraw", permission: "inventory.approve_indent", when: approved, done: "Back to a draft" },
        { label: "Close", path: "close", permission: "inventory.change_indent", when: approved, done: "Closed" },
        { label: "Reopen", path: "reopen", permission: "inventory.change_indent", when: (row) => row.status === "closed", done: "Reopened" },
        { label: "Cancel", path: "cancel", permission: "inventory.change_indent", danger: true,
          when: (row) => draft(row) || approved(row), done: "Cancelled" },
      ]}
      panels={[{
        title: "Lines", permission: "inventory.view_indentline", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as Row[]) ?? [],
        columns: [
          { key: "item_label", label: "Item" },
          { key: "quantity", label: "Asked", kind: "quantity", width: "8rem" },
          { key: "uom_code", label: "Unit", width: "5rem" },
          { key: "issued", label: "Issued", kind: "quantity", width: "8rem" },
          { key: "outstanding", label: "Still wanted", kind: "quantity", width: "8rem" },
          { key: "notes", label: "Notes" },
        ],
        adder: { label: "Add a line", permission: "inventory.add_indentline", when: draft,
          url: () => "/api/inventory/indent-lines/",
          fields: [
            { key: "item", label: "Item", kind: "pick", pick: ITEM },
            { key: "quantity", label: "Quantity", kind: "decimal" },
            { key: "notes", label: "Notes", kind: "text" },
          ],
          body: (values, record) => ({ indent: record.id, item: values.item, quantity: values.quantity, notes: values.notes }) },
        remover: { permission: "inventory.delete_indentline", when: draft,
          url: (row) => `/api/inventory/indent-lines/${row.id}/` },
      }]}
    />
  );
}
