import type { ActionDef, FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };
interface Approval { status: string; reasons: string[] }

const approvalOf = (row: Row) => row.approval as Approval | null | undefined;
const pending = (row: Row) => approvalOf(row)?.status === "pending";

/**
 * A stock adjustment or count past the company's limit is approved by
 * someone other than whoever wrote it before it posts (g105): what holds a
 * draft up, in the server's words, or who approved it.
 */
export const APPROVAL_FIELD: FieldDef = {
  key: "approval", label: "Approval", readOnly: true, existingOnly: true, wide: true,
  show: (row) => (row.approved_by_name ? `Approved by ${String(row.approved_by_name)}`
    : pending(row) ? `Needed before it posts. ${approvalOf(row)!.reasons.join(" ")}` : "Not needed"),
};

/** Offered while it is a draft and waits for one; the server refuses whoever wrote it. */
export function approveAction(draft: (row: Row) => boolean): ActionDef {
  return {
    label: "Approve", path: "approve", permission: "inventory.approve_stockadjustment",
    when: (row) => draft(row) && pending(row), done: "Approved",
    fields: [{ key: "note", label: "Note", kind: "text" }],
  };
}
