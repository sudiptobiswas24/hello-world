import { ListView, type Column } from "../../views/ListView";

interface PackagingType { id: number; code: string; name: string; deposit_per_unit: string; is_active: boolean; [key: string]: unknown }

const columns: Column<PackagingType>[] = [
  { key: "code", label: "Code", width: "9rem", sort: "code" },
  { key: "name", label: "Packaging", sort: "name" },
  { key: "deposit_per_unit", label: "Deposit a unit", kind: "money", width: "10rem" },
];

/** Jumbo bags, pallets and cores that go out with goods and are owed back. */
export default function PackagingTypes() {
  return (
    <ListView<PackagingType>
      title="Returnable packaging"
      noun={["packaging type", "packaging types"]}
      endpoint="/api/inventory/packaging-types/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/stores/packaging-types/${row.id}`}
      searchHint="Code, name"
      create={{ href: "/stores/packaging-types/new", permission: "inventory.add_packagingtype" }}
    />
  );
}
