import { date, quantity } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { PRINT_DESIGN, TOOL_KINDS, TOOL_STATUSES, UOM, WORK_CENTRE } from "./refs";

type Row = Record<string, unknown> & { id: number };

/**
 * A cylinder, die, reed or screen: its life, and what the floor's bookings have used of it. A cylinder back from
 * the engraver is recorded re-engraved, and its life counts from that day (O724); what it printed before stays in
 * its engravings below, and a re-engraving entered by mistake is voided from its own record.
 */
export default function ToolForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/tools/"
      back="/making/tools"
      backLabel="Tools"
      newTitle="New tool"
      heading={(row) => `${String(row.code)} · ${String(row.name)}`}
      state={(row) => (row.is_worn ? { label: "Worn out", tone: "warn" } : null)}
      permissions={{ add: "manufacturing.add_tool", change: "manufacturing.change_tool", delete: "manufacturing.delete_tool" }}
      fields={[
        { key: "code", label: "Code" },
        { key: "name", label: "Name" },
        { key: "kind", label: "Kind", kind: "choice", choices: TOOL_KINDS },
        { key: "design", label: "Artwork", kind: "ref", ref: PRINT_DESIGN, hint: "A cylinder's design; nothing else carries one" },
        { key: "work_centre", label: "Bank", kind: "ref", ref: WORK_CENTRE },
        { key: "life_limit", label: "Life", kind: "decimal", hint: "Each engraving's, in the unit below. Empty: nobody has said" },
        { key: "life_uom", label: "Life in", kind: "ref", ref: UOM },
        { key: "status", label: "Status", kind: "choice", choices: TOOL_STATUSES, initial: "available" },
        { key: "acquired_on", label: "Acquired", kind: "date" },
        { key: "expected_on", label: "Expected back or in", kind: "date" },
        { key: "life_since", label: "Life counted from", readOnly: true, existingOnly: true,
          show: (row) => (row.life_since ? date(String(row.life_since)) : "Its first engraving") },
        { key: "used", label: "Used", readOnly: true, existingOnly: true, show: (row) => quantity(row.used as string, 0) },
        { key: "remaining", label: "Left", readOnly: true, existingOnly: true,
          show: (row) => (row.remaining === null || row.remaining === undefined ? "—" : quantity(row.remaining as string, 0)) },
        { key: "used_ever", label: "Used in all", readOnly: true, existingOnly: true, show: (row) => quantity(row.used_ever as string, 0) },
        { key: "notes", label: "Notes", kind: "textarea" },
      ]}
      actions={[{
        label: "Re-engraved", path: "renew", permission: "manufacturing.add_toolrenewal",
        when: (row) => row.status !== "retired" && row.status !== "ordered",
        fields: [
          { key: "renewed_on", label: "Back from the engraver on", kind: "date" },
          { key: "reference", label: "Engraver's challan", kind: "text" },
          { key: "notes", label: "Notes", kind: "text" },
        ],
        done: "Re-engraving recorded; its life counts from that day",
      }]}
      panels={[
        {
          title: "Engravings", permission: "manufacturing.view_tool", endpoint: "", query: () => ({}),
          rows: (record) => ((record.engravings as Row[]) ?? []),
          columns: [
            { key: "from", label: "From", width: "10rem", render: (row) => (row.from ? date(String(row.from)) : "—") },
            { key: "renewal", label: "", width: "12rem", render: (row) => (row.renewal ? "Re-engraved" : "First engraving") },
            { key: "printed", label: "Used on it", kind: "quantity", render: (row) => quantity(row.printed as string, 0) },
          ],
        },
        {
          title: "Re-engravings", permission: "manufacturing.view_toolrenewal",
          endpoint: "/api/manufacturing/tool-renewals/", query: (record) => ({ tool: record.id }),
          href: (row) => `/making/re-engravings/${String(row.id)}`,
          columns: [
            { key: "renewed_on", label: "Back on", kind: "date", width: "10rem" },
            { key: "reference", label: "Challan", width: "10rem" },
            { key: "voided_at", label: "", render: (row) => (row.voided_at ? "Voided" : "Standing") },
          ],
        },
        {
          title: "Used on", permission: "manufacturing.view_toolusage",
          endpoint: "/api/manufacturing/tool-usage/", query: (record) => ({ tool: record.id }),
          columns: [
            { key: "entry", label: "Production entry", width: "12rem" },
            { key: "quantity", label: "Used", kind: "quantity" },
          ],
        },
      ]}
    />
  );
}
