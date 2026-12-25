import { RecordScreen } from "../../views/RecordScreen";
import { BROKER_BASIS } from "./brokerRefs";

/** A commission a broker is usually paid. Changed later, it moves no order that already took it. */
export default function BrokerSchemeForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/broker-schemes/"
      back="/sales/broker-schemes"
      backLabel="Broker schemes"
      newTitle="New broker scheme"
      heading={(row) => `${String(row.code ?? "")} · ${String(row.name ?? "")}`}
      state={(row) => (row.is_active === false ? { label: "Inactive", tone: "draft" } : null)}
      permissions={{ add: "sales.add_brokerscheme", change: "sales.change_brokerscheme", delete: "sales.delete_brokerscheme" }}
      fields={[
        { key: "code", label: "Code" },
        { key: "name", label: "Name" },
        { key: "basis", label: "Commission on", kind: "choice", choices: BROKER_BASIS.slice(1), initial: "percent" },
        { key: "rate", label: "Rate", kind: "decimal", places: 4, hint: "2 for 2% of the goods' value; 0.15 for 15 paise a sack" },
        { key: "is_active", label: "Active", kind: "bool", initial: true },
      ]}
    />
  );
}
