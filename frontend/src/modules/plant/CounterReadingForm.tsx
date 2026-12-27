import { dateTime, quantity } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { MACHINE } from "./refs";

const KINDS: [string, string][] = [["picks", "Loom picks"], ["kg", "Extruder kilogrammes"]];

/**
 * One reading a machine's counter posted (L25), or a reset a supervisor recorded: the counter reset or replaced,
 * and what it reads now, so the next reading counts from there. Never edited; the latest of a counter is voided.
 */
export default function CounterReadingForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/counter-readings/"
      createUrl="/api/manufacturing/counter-readings/reset/"
      back="/plant/counter-readings"
      backLabel="Counter readings"
      newTitle="Record a counter reset"
      heading={(row) => `${String(row.machine_code)} ${row.is_reset ? "reset to" : "read"} ${quantity(row.value as string, 3)}`}
      state={(row) => (row.voided_at ? { label: "Voided", tone: "draft" } : row.is_reset ? { label: "Reset", tone: "info" } : null)}
      permissions={{ add: "manufacturing.change_counterreading" }}
      fields={[
        { key: "machine", label: "Machine", kind: "ref", ref: MACHINE, createOnly: true, show: (row) => String(row.machine_code) },
        { key: "kind", label: "Counter", kind: "choice", choices: KINDS, initial: "picks", createOnly: true },
        { key: "value", label: "Reads now", kind: "decimal", places: 3, createOnly: true,
          hint: "What the new or reset counter shows: the next reading counts from here" },
        { key: "reason", label: "Why it starts again", createOnly: true },
        // When the counter showed it decides whose run it is (O813); a reading held through an outage is received later.
        { key: "taken_at", label: "Counter showed", readOnly: true, existingOnly: true,
          show: (row) => dateTime((row.taken_at ?? row.read_at) as string) },
        { key: "read_at", label: "Received", readOnly: true, existingOnly: true, show: (row) => dateTime(row.read_at as string) },
        { key: "moved", label: "Moved since the reading before", readOnly: true, existingOnly: true,
          show: (row) => quantity(row.moved as string, 3) },
        { key: "work_order_number", label: "Run", readOnly: true, existingOnly: true,
          show: (row) => String(row.work_order_number || row.no_run || "") },
        { key: "metres", label: "Metres", readOnly: true, existingOnly: true,
          show: (row) => (row.metres == null ? "" : quantity(row.metres as string, 2)) },
        { key: "kg", label: "Kilogrammes", readOnly: true, existingOnly: true,
          show: (row) => (row.kg == null ? "" : quantity(row.kg as string, 3)) },
        { key: "voided_reason", label: "Why voided", readOnly: true, existingOnly: true },
      ]}
      actions={[{
        label: "Void", path: "void", permission: "manufacturing.change_counterreading", danger: true,
        when: (row) => !row.voided_at, done: "Voided; the next reading counts from the one before",
        fields: [{ key: "reason", label: "Why", kind: "text" }],
      }]}
    />
  );
}
