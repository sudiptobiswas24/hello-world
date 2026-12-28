import { Link } from "react-router";

import { date, dateTime } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { EMPLOYEE, MACHINE } from "./refs";

const TONES: Record<string, string> = { open: "open", in_hand: "info", done: "done", declined: "draft", withdrawn: "void" };

/**
 * A fault the floor reported (L11), raised at a station by PIN or here on the operator's behalf. What was said is
 * never edited: maintenance takes it up as a job or declines it, and whoever raised it in error withdraws it.
 */
export default function MaintenanceRequestForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/maintenance-requests/"
      back="/plant/faults"
      backLabel="Faults reported"
      newTitle="Report a fault"
      heading={(row) => `${String(row.machine_code)} · ${String(row.fault)}`}
      state={(row) => ({ label: String(row.state_label), tone: TONES[String(row.state)] ?? "open" })}
      permissions={{ add: "manufacturing.add_maintenancerequest" }}
      fields={[
        { key: "machine", label: "Machine", kind: "ref", ref: MACHINE, createOnly: true, show: (row) => String(row.machine_code) },
        { key: "raised_by", label: "Reported by", kind: "pick", pick: EMPLOYEE, createOnly: true,
          show: (row) => String(row.raised_by_name) },
        { key: "fault", label: "What is wrong", createOnly: true, wide: true },
        { key: "machine_stopped", label: "Machine stopped", kind: "bool", createOnly: true },
        { key: "raised_at", label: "Reported at", readOnly: true, existingOnly: true, show: (row) => dateTime(row.raised_at as string) },
        { key: "station_code", label: "At station", readOnly: true, existingOnly: true },
        { key: "warranty", label: "Warranty", readOnly: true, existingOnly: true },
        { key: "job_due_on", label: "Job due", readOnly: true, existingOnly: true,
          show: (row) => (row.job ? <Link to={`/plant/jobs/${String(row.job)}`}>{date(row.job_due_on as string)}</Link> : "") },
        { key: "job_done_on", label: "Job done", readOnly: true, existingOnly: true, show: (row) => date(row.job_done_on as string) },
        { key: "declined_reason", label: "Why declined", readOnly: true, existingOnly: true },
        { key: "withdrawn_reason", label: "Why withdrawn", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Take up", path: "take-up", permission: "manufacturing.add_maintenancejob", primary: true,
          when: (row) => row.state === "open", done: "A job is on the board for it",
          fields: [
            { key: "due_on", label: "Due on", kind: "date" },
            { key: "planned_minutes", label: "Planned minutes", kind: "decimal", places: 2 },
            { key: "technician", label: "Fitter", kind: "pick", pick: EMPLOYEE },
          ] },
        { label: "Decline", path: "decline", permission: "manufacturing.add_maintenancejob",
          when: (row) => row.state === "open", done: "Declined", fields: [{ key: "reason", label: "Why", kind: "text" }] },
        { label: "Undo the decline", path: "undo-decline", permission: "manufacturing.add_maintenancejob",
          when: (row) => row.state === "declined", done: "Open again" },
        { label: "Withdraw", path: "withdraw", permission: "manufacturing.change_maintenancerequest", danger: true,
          when: (row) => row.state === "open" || row.state === "declined", done: "Withdrawn",
          fields: [{ key: "reason", label: "Why", kind: "text" }] },
      ]}
    />
  );
}
