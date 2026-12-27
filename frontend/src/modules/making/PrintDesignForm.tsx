import { date, quantity } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const PARTY: FieldDef["pick"] = { endpoint: "/api/core/parties/", permission: "core.view_party", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/**
 * A customer's artwork as the press prints it: its colours, the customer's artwork in sales it is approved by, and
 * how long its cylinders take to engrave. Whether it is approved, when and by whom are read off the latest version
 * of that artwork sent to the customer (O822), the same answer the release gate reads; never typed here.
 */
export default function PrintDesignForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/print-designs/"
      back="/making/designs"
      backLabel="Print designs"
      newTitle="New print design"
      heading={(row) => String(row.code ?? "") + " · " + String(row.name ?? "")}
      state={(row) => (row.is_active === false ? { label: "Inactive", tone: "draft" } : null)}
      permissions={{ add: "manufacturing.add_printdesign", change: "manufacturing.change_printdesign", delete: "manufacturing.delete_printdesign" }}
      fields={(value) => [
        { key: "code", label: "Code" },
        { key: "name", label: "Name" },
        { key: "customer", label: "Customer", kind: "pick", pick: PARTY, hint: "Whose artwork it is" },
        { key: "colours", label: "Colours", kind: "integer", initial: 1, hint: "How many colours it prints in" },
        { key: "artwork", label: "Customer's artwork", kind: "pick", hint: "Its approval is read off the version the customer was last sent",
          show: (row) => String(row.artwork_title || "—"),
          pick: { endpoint: "/api/sales/artworks/", permission: "sales.view_artwork",
            // Of the bag its specifications print, where it prints one (O951): another bag's is refused beside the box.
            query: { ...(value.customer ? { customer: String(value.customer) } : {}),
              ...(value.prints_item ? { item: String(value.prints_item) } : {}), is_active: "true" },
            label: (row: Row) => String(row.title) } },
        { key: "artwork_reference", label: "Artwork reference", hint: "Where the approved file lives" },
        { key: "engraving_lead_days", label: "Engraving lead days", kind: "integer", hint: "Days from ordering a cylinder to having it at the press" },
        { key: "is_active", label: "Active", kind: "bool", initial: true },
        { key: "notes", label: "Notes", kind: "textarea" },
        { key: "is_approved", label: "Approved", readOnly: true, show: (row) => (row.is_approved ? `Yes, v${String(row.approved_version)}` : "No") },
        { key: "approved_on", label: "Approved on", readOnly: true, show: (row) => (row.approved_on ? date(row.approved_on as string) : "—") },
        { key: "approved_by", label: "Approved by", readOnly: true, show: (row) => String(row.approved_by || "—") },
        { key: "cylinders_short_by", label: "Cylinders short by", readOnly: true },
        { key: "ready_on", label: "Ready on", readOnly: true },
      ]}
      panels={[{
        // PrintDesign.cylinder_set (O736): the cylinders it can print with today; fewer than its colours, it cannot.
        title: "Its cylinder set", permission: "manufacturing.view_tool", endpoint: "", query: () => ({}),
        read: { path: (record) => `/api/manufacturing/print-designs/${String(record.id)}/cylinders/`,
          rows: (data) => ((data as Row).tools as Row[] ?? []).map((tool) => ({ ...tool, id: Number(tool.id) })) },
        href: (row) => `/making/tools/${String(row.id)}`,
        columns: [
          { key: "code", label: "Cylinder" },
          { key: "name", label: "Name" },
          { key: "used", label: "Printed on this engraving", kind: "quantity",
            render: (row) => (row.used == null ? "" : quantity(row.used as string, 0)) },
          { key: "remaining", label: "Left", kind: "quantity",
            render: (row) => (row.remaining == null ? "" : quantity(row.remaining as string, 0)) },
        ],
      }]}
    />
  );
}
