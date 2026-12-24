import { RecordScreen } from "../../views/RecordScreen";
import { BIN, LOT, REASON, WAREHOUSE } from "./refs";

type Row = Record<string, unknown> & { id: number };
const draft = (row: Row) => row.status === "draft";
const out = (row: Row) => row.status === "out" && row.kind === "returnable";
const lost = (row: Row) => row.status === "lost";
const AWAY = { ...WAREHOUSE!, query: { is_out_for_repair: "true", is_active: "true" } };
// Only a shelf goods are sent out from: approval refuses a quarantine bay, transit, a repairer's or another's goods.
const SHELF = { ...WAREHOUSE!, query: { shelves: "true" } };

// The gate's own pickers: an item or an asset by code and name, never its price.
const ITEM = { endpoint: "/api/inventory/gate-passes/items/", permission: "inventory.view_gatepass",
  label: (row: Record<string, unknown>) => `${String(row.sku)} · ${String(row.name)}` };
const ASSET = { endpoint: "/api/inventory/gate-passes/assets/", permission: "inventory.view_gatepass",
  label: (row: Record<string, unknown>) => `${String(row.number)} · ${String(row.name)}` };
const VISIT = { endpoint: "/api/inventory/gate-visits/", permission: "inventory.view_gatevisit", query: { status: "in" },
  label: (row: Record<string, unknown>) => `${String(row.number)} · ${String(row.vehicle_number)}` };

/** A gate pass: written, approved before its vehicle leaves, out with it, and back in part or in full. */
export default function GatePassForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/gate-passes/"
      links={[{ label: "PDF", href: (row) => `/api/inventory/gate-passes/${String(row.id)}/pdf/` }]}
      back="/stores/gate-passes"
      backLabel="Gate passes"
      newTitle="New gate pass"
      heading={(row) => String(row.number || "Gate pass")}
      state={(row) => ({ label: `${String(row.status)}${row.overdue ? ", overdue" : ""}`,
        tone: row.status === "returned" || row.status === "lost" ? "done" : row.status === "cancelled" ? "draft" : "open" })}
      permissions={{ add: "inventory.add_gatepass", change: "inventory.change_gatepass" }}
      editable={draft}
      fields={[
        { key: "kind", label: "Kind", kind: "choice", choices: [["returnable", "Returnable"], ["non_returnable", "Non-returnable"]], createOnly: true },
        { key: "pass_date", label: "Date", kind: "date" },
        { key: "party_name", label: "To", kind: "text", hint: "The repairer, the buyer" },
        { key: "party_address", label: "Their address", kind: "textarea", hint: "As the challan names it" },
        { key: "party_gstin", label: "Their GSTIN", kind: "text", hint: "When they are registered" },
        { key: "purpose", label: "Purpose", kind: "text" },
        { key: "expected_return_date", label: "Due back", kind: "date", hint: "A returnable pass" },
        { key: "visit", label: "Vehicle", kind: "ref", ref: VISIT },
        { key: "from_warehouse", label: "Leaves from", kind: "ref", ref: SHELF,
          hint: "A returnable pass carrying stock: the shelf it is taken off while it is out" },
        { key: "repair_warehouse", label: "Out for repair at", kind: "ref", ref: AWAY,
          hint: "Where it is on the books while out. Blank: the plant's one" },
        { key: "approved_by_name", label: "Approved by", kind: "text", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Approve", path: "approve", permission: "inventory.approve_gatepass", primary: true, when: draft, done: "Approved" },
        { label: "Out on foot", path: "leave", permission: "inventory.change_gatepass", primary: true,
          when: (row) => row.status === "approved" && !row.visit, done: "Out" },
        { label: "Back in", path: "returned", permission: "inventory.add_gatepassreturn", primary: true, when: out, done: "Recorded",
          fields: (record) => [
            { key: "line", label: "What", kind: "choice",
              choices: ((record.lines as Row[]) ?? []).filter((line) => Number(line.outstanding) > 0)
                .map((line) => [String(line.id), String(line.label)] as [string, string]) },
            { key: "quantity", label: "How many", kind: "decimal" },
            { key: "returned_on", label: "On", kind: "date" },
            { key: "condition", label: "Condition", kind: "choice", choices: [["good", "Good"], ["damaged", "Damaged"]] },
            { key: "note", label: "Note", kind: "text" },
            { key: "warehouse", label: "Back to", kind: "ref", ref: WAREHOUSE,
              hint: "Good: a shelf, blank for the one it left. Damaged: a quarantine bay" },
            { key: "reason", label: "Or written off as", kind: "ref", ref: REASON, hint: "Damaged beyond use" },
          ] },
        { label: "Close as lost", path: "close-lost", permission: "inventory.approve_gatepass", danger: true, when: out,
          // Above the company's limit the write-off waits for the Controller's approval; asked again once approved.
          done: (row) => row.write_off_waiting ? "Waiting: the write-off needs approval before the pass closes" : "Closed as lost",
          fields: [
            { key: "reason", label: "Written off as", kind: "ref", ref: REASON },
            { key: "note", label: "Why it is not coming back", kind: "text" },
            { key: "on_date", label: "On", kind: "date" },
          ] },
        { label: "Reopen", path: "reopen", permission: "inventory.approve_gatepass", when: lost, done: "Out again",
          fields: [{ key: "reason", label: "Why", kind: "text" }, { key: "on_date", label: "On", kind: "date" }] },
        { label: "Cancel", path: "cancel", permission: "inventory.change_gatepass", danger: true,
          when: (row) => row.status === "draft" || row.status === "approved", done: "Cancelled",
          fields: [{ key: "reason", label: "Why", kind: "text" }] },
      ]}
      panels={[{
        title: "Lines", permission: "inventory.view_gatepass", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as Row[]) ?? [],
        columns: [
          { key: "label", label: "What" },
          { key: "quantity", label: "Quantity", kind: "quantity", width: "9rem" },
          { key: "value", label: "Value", kind: "money", width: "9rem" },
          { key: "returned", label: "Back", kind: "quantity", width: "8rem" },
          { key: "outstanding", label: "Still out", kind: "quantity", width: "8rem" },
        ],
        adder: { label: "Add a line", permission: "inventory.add_gatepassline", when: draft,
          url: () => "/api/inventory/gate-pass-lines/",
          fields: [
            { key: "item", label: "Item", kind: "pick", pick: ITEM },
            { key: "asset", label: "Or an asset", kind: "pick", pick: ASSET },
            { key: "quantity", label: "Quantity", kind: "decimal" },
            { key: "lot", label: "Batch", kind: "pick", pick: LOT, hint: "A returnable item tracked by batch" },
            { key: "bin", label: "Off shelf", kind: "ref", ref: BIN, hint: "A returnable item from a store that keeps bins" },
            { key: "value", label: "Value", kind: "money", hint: "For the challan. Blank: what the stock leaves at" },
          ],
          body: (values, record) => ({ gate_pass: record.id, item: values.item, asset: values.asset,
            quantity: values.quantity || (values.asset ? "1" : values.quantity), value: values.value || null,
            lot: values.lot || null, bin: values.bin || null }) },
        remover: { permission: "inventory.delete_gatepassline", when: draft,
          url: (row) => `/api/inventory/gate-pass-lines/${row.id}/` },
      }, {
        title: "Came back", permission: "inventory.view_gatepass", endpoint: "", query: () => ({}),
        rows: (record) => ((record.lines as Row[]) ?? []).flatMap((line) => ((line.returns as Row[]) ?? [])
          .map((entry) => ({ ...entry, label: line.label }))),
        columns: [
          { key: "returned_on", label: "On", kind: "date", width: "8rem" },
          { key: "label", label: "What" },
          { key: "quantity", label: "Quantity", kind: "quantity", width: "8rem" },
          { key: "condition", label: "Condition", width: "7rem" },
          { key: "note", label: "Note" },
          { key: "cancelled_at", label: "Cancelled", kind: "date", width: "8rem" },
        ],
        rowAction: { label: "Clear to its shelf", permission: "inventory.add_stockadjustment", done: "Cleared",
          // Damaged goods in a quarantine bay, looked at and found fit (O730): back to the shelf they left.
          when: (row) => row.condition === "damaged" && Boolean(row.warehouse) && !row.cleared_to && !row.cancelled_at,
          url: (_row, record) => `/api/inventory/gate-passes/${String(record.id)}/clear/`,
          body: (row) => ({ entry: row.id }) },
      }, {
        title: "Closed as lost", permission: "inventory.view_gatepass", endpoint: "", query: () => ({}),
        rows: (record) => (record.losses as Row[]) ?? [],
        columns: [
          { key: "closed_on", label: "On", kind: "date", width: "8rem" },
          { key: "adjustment_number", label: "Written off by", width: "10rem" },
          { key: "note", label: "Why" },
          { key: "found_reason", label: "Reopened because" },
        ],
      }]}
    />
  );
}
