import { date } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Equipment {
  id: number; code: string; name: string; machine_code: string; stands_in: string; maker: string; serial_number: string;
  vendor_name: string; warranty_until: string | null; warranty_label: string; is_active: boolean; [key: string]: unknown;
}

const columns: Column<Equipment>[] = [
  { key: "code", label: "Tag", sort: "code", width: "8rem" },
  { key: "name", label: "What" },
  { key: "machine_code", label: "Machine", width: "7rem" },
  { key: "stands_in", label: "Where", width: "7rem" },
  { key: "maker", label: "Maker", width: "9rem" },
  { key: "serial_number", label: "Serial", width: "9rem" },
  { key: "vendor_name", label: "Bought from", width: "11rem" },
  { key: "warranty_until", label: "Warranty to", sort: "warranty_until", width: "9rem", render: (row) => date(row.warranty_until) },
  { key: "warranty_label", label: "Warranty", width: "10rem", render: (row) => (row.is_active ? row.warranty_label : "Retired") },
];

/** The equipment register (L11): what the fitters keep running, its maker's serial, its warranty and its papers. */
export default function EquipmentList() {
  return (
    <ListView<Equipment>
      title="Equipment register"
      noun={["piece of equipment", "pieces of equipment"]}
      endpoint="/api/manufacturing/equipment/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/plant/equipment/${row.id}`}
      searchHint="Tag, maker, serial, machine or vendor"
      facets={[{ label: "In use", params: { is_active: "true" } }, { label: "Retired", params: { is_active: "false" } }]}
      create={{ href: "/plant/equipment/new", permission: "manufacturing.add_equipment" }}
    />
  );
}
