import { dateTime } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { APPROVAL_FIELD, approveAction } from "./approval";
import { BIN, ITEM, LOT, REASON, WAREHOUSE } from "./refs";

type Row = Record<string, unknown> & { id: number };
const counting = (row: Row) => !row.posted;

const sheet = (row: Row) => `/api/inventory/stock-counts/${row.id}/sheet/`;
const holding = (row: Row) => counting(row) && Boolean(row.frozen_at);

/**
 * A count sheet. Each line freezes what the books said the moment it was
 * added, so stock moving while the store is counted does not read as a
 * loss; posting books the differences as one adjustment.
 *
 * A whole-warehouse sheet lists every place the books hold stock, and posts only once each is counted, or with
 * what nobody counted taken as found nil (O732). The warehouse can be frozen while it is counted: nothing moves in
 * or out until the count posts or the freeze is released.
 */
export default function CountForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/stock-counts/"
      back="/stores/counts"
      backLabel="Stock counts"
      newTitle="New stock count"
      heading={(row) => String(row.number || "Count")}
      state={(row) => (row.posted ? { label: "Posted", tone: "done" } : { label: "Counting", tone: "open" })}
      permissions={{ add: "inventory.add_stockcount", change: "inventory.change_stockcount", delete: "inventory.delete_stockcount" }}
      editable={counting}
      fields={[
        { key: "count_date", label: "Counted on", kind: "date" },
        { key: "warehouse", label: "Warehouse", kind: "ref", ref: WAREHOUSE, createOnly: true },
        { key: "reason", label: "Differences booked as", kind: "ref", ref: REASON },
        { key: "counted_by", label: "Counted by", kind: "text" },
        { key: "whole_warehouse", label: "Whole warehouse", kind: "bool",
          hint: "Posts only once everything the books hold there is counted" },
        { key: "cycle_items", label: "Cycle count of", readOnly: true, existingOnly: true,
          show: (row) => { const raised = ((row.cycle_items as unknown[]) ?? []).length;
            return raised ? `${raised} item${raised === 1 ? "" : "s"} due by class: all must be counted` : "Not a cycle count"; } },
        { key: "frozen_at", label: "Frozen since", readOnly: true, existingOnly: true,
          show: (row) => (row.frozen_at ? dateTime(row.frozen_at as string) : "Not frozen") },
        { key: "memo", label: "Memo", kind: "text", wide: true },
        APPROVAL_FIELD,
      ]}
      actions={[approveAction(counting), { label: "Post the differences", path: "post", permission: "inventory.change_stockcount",
        when: counting, primary: true, done: "Posted", fields: (row) => [{ key: "memo", label: "Memo", kind: "text" },
          ...(row.whole_warehouse || ((row.cycle_items as unknown[]) ?? []).length ? [{ key: "uncounted_as_nil", label: "What was not counted was not found", kind: "bool" as const,
            hint: "Writes off everything still on the Not counted list" }] : [])] },
        { label: "Freeze the warehouse", path: "freeze", permission: "inventory.change_stockcount",
          when: (row) => counting(row) && !row.frozen_at, done: "Frozen: nothing moves in or out" },
        { label: "Release the freeze", path: "release", permission: "inventory.change_stockcount", when: holding,
          done: "Released" }]}
      panels={[{
        title: "Not counted", permission: "inventory.view_stockcount", endpoint: "", query: () => ({}),
        read: { path: (row) => `${sheet(row)}?uncounted=true`, rows: (data) => data as Row[] },
        columns: [
          { key: "item_label", label: "Item" },
          { key: "lot_code", label: "Batch", width: "9rem" },
          { key: "bin_code", label: "Bin", width: "7rem" },
          // Left out for a counter, who counts blind until the sheet posts (READS_THE_BOOKS).
          { key: "quantity", label: "Books say", kind: "quantity", width: "9rem" },
        ],
      }, {
        title: "Counted", permission: "inventory.view_stockcount", endpoint: "", query: () => ({}),
        rows: (record) => (record.lines as Row[]) ?? [],
        columns: [
          { key: "item_label", label: "Item" },
          { key: "lot_code", label: "Batch", width: "9rem" },
          { key: "bin_code", label: "Bin", width: "7rem" },
          { key: "system_quantity", label: "Books said", kind: "quantity", width: "9rem" },
          { key: "counted_quantity", label: "Counted", kind: "quantity", width: "9rem" },
          { key: "variance", label: "Difference", kind: "quantity", width: "9rem" },
        ],
        adder: { label: "Add a count", permission: "inventory.add_stockcountline", when: counting,
          url: (record) => `/api/inventory/stock-counts/${record.id}/add/`,
          fields: [
            { key: "item", label: "Item", kind: "pick", pick: ITEM },
            { key: "counted_quantity", label: "Counted", kind: "decimal" },
            { key: "lot", label: "Batch", kind: "pick", pick: LOT, hint: "For an item tracked by batch" },
            { key: "bin", label: "Bin", kind: "ref", ref: BIN },
          ],
          body: (values) => values },
        remover: { permission: "inventory.delete_stockcountline", when: counting,
          url: (row) => `/api/inventory/stock-count-lines/${row.id}/` },
      }]}
    />
  );
}
