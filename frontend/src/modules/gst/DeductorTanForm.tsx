import { RecordScreen } from "../../views/RecordScreen";
import { CUSTOMER } from "../stores/partyRefs";

/**
 * One deductor's TAN and the customer it is. Moved to another customer, or deleted, only while no live Form 26AS
 * match goes through it: the server says how many, and to undo them first.
 */
export default function DeductorTanForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/deductor-tans/"
      back="/accounts/deductor-tans"
      backLabel="Deductor TANs"
      newTitle="A deductor's TAN"
      heading={(row) => `${String(row.tan ?? "")} · ${String(row.customer_name ?? "")}`}
      permissions={{ add: "gst.add_deductortan", change: "gst.change_deductortan", delete: "gst.delete_deductortan" }}
      fields={[
        { key: "tan", label: "TAN", hint: "Ten characters, as Form 26AS shows it: four letters, five digits, a letter" },
        { key: "customer", label: "Customer", kind: "pick", pick: CUSTOMER, show: (row) => String(row.customer_name ?? "") },
        { key: "name", label: "Deductor as Form 26AS names it" },
      ]}
    />
  );
}
