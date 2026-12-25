import { RecordScreen } from "../../views/RecordScreen";
import { ITEM, LOT, REASON, WAREHOUSE } from "./refs";

type Row = Record<string, unknown> & { id: number };
const draft = (row: Row) => row.status === "draft";
const inTransit = (row: Row) => row.status === "in_transit";
// What a lorry brought, line by line (O731): a box for each line still to arrive, sent as {line id: quantity}.
// Exact text from the server: a line is still to arrive when its figure has a digit other than nought.
const stillToArrive = (row: Row) => ((row.lines as Row[]) ?? []).filter((line) => /[1-9]/.test(String(line.outstanding)));

/**
 * A transfer: lines while a draft; then posted in one step, or dispatched
 * into transit and received at the other end, short if the lorry was.
 */
export default function TransferForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/stock-transfers/"
      links={[{ label: "PDF", href: (row) => `/api/inventory/stock-transfers/${String(row.id)}/pdf/` }]}
      back="/stores/transfers"
      backLabel="Transfers"
      newTitle="New transfer"
      heading={(row) => String(row.number || "Transfer")}
      state={(row) => ({ label: String(row.status).replace(/_/g, " "),
        tone: row.status === "received" || row.status === "posted" || row.status === "closed_short" ? "done" : row.status === "cancelled" ? "draft" : "open" })}
      permissions={{ add: "inventory.add_stocktransfer", change: "inventory.change_stocktransfer", delete: "inventory.delete_stocktransfer" }}
      editable={draft}
      fields={[
        { key: "transfer_date", label: "Date", kind: "date" },
        { key: "from_warehouse", label: "From", kind: "ref", ref: WAREHOUSE },
        { key: "to_warehouse", label: "To", kind: "ref", ref: WAREHOUSE },
        { key: "transit_warehouse", label: "Through", kind: "ref", ref: WAREHOUSE, hint: "A transit warehouse, for goods on a lorry; empty to move them at once" },
        { key: "reference", label: "Reference", kind: "text", hint: "Lorry, challan" },
        { key: "memo", label: "Memo", kind: "text", wide: true },
      ]}
      actions={[
        { label: "Post", path: "post", permission: "inventory.change_stocktransfer", primary: true,
          when: (row) => draft(row) && !row.transit_warehouse, done: "Moved" },
        { label: "Dispatch", path: "dispatch", permission: "inventory.change_stocktransfer", primary: true,
          when: (row) => draft(row) && Boolean(row.transit_warehouse), done: "On its way" },
        { label: "Receive all", path: "receive", permission: "inventory.change_stocktransfer", primary: true,
          when: (row) => row.status === "in_transit", done: "Received" },
        { label: "Receive part", path: "receive", permission: "inventory.change_stocktransfer", when: inTransit,
          done: "Received",
          fields: (row) => stillToArrive(row).map((line) => ({ key: `line_${String(line.id)}`, kind: "decimal" as const,
            label: `${String(line.item_label)}${line.lot_code ? ` (${String(line.lot_code)})` : ""}`,
            hint: `Still to arrive: ${String(line.outstanding)}` })),
          body: (values) => ({ quantities: Object.fromEntries(Object.entries(values)
            .filter(([, value]) => value !== undefined && value !== null && value !== "")
            .map(([key, value]) => [key.replace("line_", ""), value])) }) },
        { label: "Close short", path: "close-short", permission: "inventory.add_stockadjustment", danger: true,
          when: inTransit,
          // Above the company's limit the write-off waits for the Controller's approval; asked again once approved.
          done: (row) => row.write_off_waiting ? "Waiting: the write-off needs approval before the transfer closes" : "Closed short",
          fields: [
            { key: "reason", label: "Written off as", kind: "ref", ref: REASON },
            { key: "note", label: "What happened to the rest", kind: "text" },
            { key: "on_date", label: "On", kind: "date" },
          ] },
        { label: "Reopen", path: "reopen-short", permission: "inventory.add_stockadjustment",
          when: (row) => row.status === "closed_short", done: "In transit again",
          fields: [{ key: "reason", label: "Why", kind: "text" }, { key: "on_date", label: "On", kind: "date" }] },
        // Not on a draft, which has moved nothing and is deleted instead: the server refuses it there (inv7). A
        // received transfer is cancelled too, the model's reverse path: every hop sent back, latest first, while the
        // shelf it reached still holds the goods. Offered only in transit, a direct transfer to the wrong store
        // could be undone only by a second transfer nothing tied to the first (round 2). Closed short, it is
        // reopened first.
        { label: "Cancel", path: "cancel", permission: "inventory.change_stocktransfer", danger: true,
          when: (row) => row.status === "in_transit" || row.status === "received", done: "Cancelled",
          fields: [{ key: "memo", label: "Why", kind: "text" }] },
      ]}
      panels={[{
        title: "Lines", permission: "inventory.view_stocktransfer", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as Row[]) ?? [],
        columns: [
          { key: "item_label", label: "Item" },
          { key: "lot_code", label: "Batch", width: "9rem" },
          { key: "quantity", label: "Quantity", kind: "quantity", width: "9rem" },
          { key: "outstanding", label: "Still to arrive", kind: "quantity", width: "10rem" },
        ],
        adder: { label: "Add a line", permission: "inventory.add_stocktransferline", when: draft,
          url: () => "/api/inventory/stock-transfer-lines/",
          fields: [
            { key: "item", label: "Item", kind: "pick", pick: ITEM },
            { key: "quantity", label: "Quantity", kind: "decimal" },
            { key: "lot", label: "Batch", kind: "pick", pick: LOT },
          ],
          body: (values, record) => ({ transfer: record.id, item: values.item, quantity: values.quantity, lot: values.lot }) },
        remover: { permission: "inventory.delete_stocktransferline", when: draft,
          url: (row) => `/api/inventory/stock-transfer-lines/${row.id}/` },
      }, {
        title: "Closed short", permission: "inventory.view_stocktransfer", endpoint: "", query: () => ({}),
        rows: (record) => (record.short_closes as Row[]) ?? [],
        columns: [
          { key: "closed_on", label: "On", kind: "date", width: "8rem" },
          { key: "adjustment_number", label: "Written off by", width: "10rem" },
          { key: "note", label: "What happened" },
          { key: "reopened_reason", label: "Reopened because" },
        ],
      }]}
    />
  );
}
