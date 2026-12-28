import { RecordScreen } from "../../views/RecordScreen";

export default function PackagingTypeForm() {
  return (
    <RecordScreen
      endpoint="/api/inventory/packaging-types/"
      back="/stores/packaging-types"
      backLabel="Returnable packaging"
      newTitle="New returnable packaging"
      heading={(row) => String(row.name)}
      permissions={{ add: "inventory.add_packagingtype", change: "inventory.change_packagingtype" }}
      fields={[
        { key: "code", label: "Code", createOnly: true },
        { key: "name", label: "Name" },
        { key: "deposit_per_unit", label: "Deposit a unit", kind: "money",
          hint: "Zero for none. A change applies from now on; each movement keeps its own rate" },
        { key: "is_active", label: "In use", kind: "bool", initial: true },
      ]}
    />
  );
}
