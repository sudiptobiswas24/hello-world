import { today } from "../../forms/fields";
import { date, quantity } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { SHIFT, UOM, WORK_CENTRE } from "../making/refs";
import { MACHINE } from "../floor/refs";


const each = (code: unknown) => String(code || "Each");

/**
 * What one machine should make in one shift, from a day. Superseded by a new one from the day it changes, never
 * edited, so last month's report still reads against last month's target; one not yet in force can be taken back.
 */
export default function TargetForm() {
  const fields: FieldDef[] = [
    { key: "work_centre", label: "Section", kind: "ref", ref: WORK_CENTRE, createOnly: true, show: (row) => String(row.work_centre_code ?? "") },
    { key: "machine", label: "Machine", kind: "ref", ref: MACHINE, createOnly: true, hint: "Blank: each machine of the section", show: (row) => each(row.machine_code) },
    { key: "shift", label: "Shift", kind: "ref", ref: SHIFT, createOnly: true, hint: "Blank: each shift", show: (row) => each(row.shift_code) },
    { key: "quantity", label: "A shift", kind: "decimal", createOnly: true, hint: "What one machine should make in one shift",
      show: (row) => quantity(row.quantity as string, 3) },
    { key: "uom", label: "Unit", kind: "ref", ref: UOM, createOnly: true, show: (row) => String(row.uom_code ?? "") },
    { key: "valid_from", label: "From", kind: "date", createOnly: true },
    { key: "note", label: "Note", createOnly: true, wide: true },
  ];
  return (
    <RecordScreen
      endpoint="/api/manufacturing/production-targets/"
      back="/plant/targets"
      backLabel="Production targets"
      newTitle="New production target"
      heading={(row) => `${String(row.machine_code || row.work_centre_code || "")}${row.shift_code ? ` · ${String(row.shift_code)} shift` : ""} · from ${date(row.valid_from as string)}`}
      permissions={{ add: "manufacturing.add_productiontarget", delete: "manufacturing.delete_productiontarget" }}
      deletable={(row) => String(row.valid_from ?? "") > today()}
      fields={fields}
    />
  );
}
