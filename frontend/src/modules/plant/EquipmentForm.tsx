import { RecordScreen } from "../../views/RecordScreen";
import { VENDOR } from "../making/refs";
import { MACHINE, WORK_CENTRE } from "./refs";

/**
 * One piece of equipment in the register (L11). Its papers (invoice, warranty card, manual, service contract) are
 * attached below; a record with papers is retired, not deleted.
 */
export default function EquipmentForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/equipment/"
      back="/plant/equipment"
      backLabel="Equipment register"
      newTitle="New equipment"
      heading={(row) => `${String(row.code)} · ${String(row.name)}`}
      state={(row) => (!row.is_active ? { label: "Retired", tone: "draft" }
        : row.warranty === "ending" ? { label: "Warranty ending", tone: "warn" }
        : row.warranty === "in" ? { label: "In warranty", tone: "good" } : null)}
      permissions={{ add: "manufacturing.add_equipment", change: "manufacturing.change_equipment",
        delete: "manufacturing.delete_equipment" }}
      fields={[
        { key: "code", label: "Tag" },
        { key: "name", label: "What it is" },
        { key: "machine", label: "Machine", kind: "ref", ref: MACHINE, hint: "The production machine it is, where it is one",
          show: (row) => String(row.machine_code || "") },
        { key: "work_centre", label: "Work centre", kind: "ref", ref: WORK_CENTRE,
          hint: "Where it stands or what it serves, if it is no machine; a machine's own bank otherwise" },
        { key: "maker", label: "Maker" },
        { key: "model_number", label: "Model" },
        { key: "serial_number", label: "Serial number" },
        { key: "vendor", label: "Bought from", kind: "pick", pick: VENDOR, show: (row) => String(row.vendor_name || "") },
        { key: "bought_on", label: "Bought on", kind: "date" },
        { key: "installed_on", label: "Installed on", kind: "date" },
        { key: "warranty_until", label: "Warranty to", kind: "date", hint: "The last day it covers" },
        { key: "warranty_terms", label: "Warranty covers" },
        { key: "warranty_said", label: "Warranty today", readOnly: true, existingOnly: true },
        { key: "is_active", label: "In use", kind: "bool", initial: true },
        { key: "notes", label: "Notes", kind: "textarea", wide: true },
      ]}
    />
  );
}
