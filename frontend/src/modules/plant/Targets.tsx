import { quantity } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "work_centre_code", label: "Section", width: "8rem" },
  { key: "machine_code", label: "Machine", width: "8rem", render: (row) => String(row.machine_code || "Each") },
  { key: "shift_code", label: "Shift", width: "6rem", render: (row) => String(row.shift_code || "Each") },
  { key: "quantity", label: "A shift", kind: "quantity", width: "9rem",
    render: (row) => `${quantity(row.quantity as string, 0)} ${String(row.uom_code ?? "")}` },
  { key: "valid_from", label: "From", kind: "date", width: "8rem" },
  { key: "note", label: "Note" },
];

/** What each machine should make in a shift, from a day: what yesterday is read against. */
export default function Targets() {
  return (
    <ListView<Row>
      title="Production targets"
      noun={["target", "targets"]}
      endpoint="/api/manufacturing/production-targets/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/plant/targets/${row.id}`}
      searchHint="Section or machine"
      create={{ href: "/plant/targets/new", permission: "manufacturing.add_productiontarget" }}
    />
  );
}
