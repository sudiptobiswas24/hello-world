import { date } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";

/** A half punch: enter the day under Attendance, or dismiss it with the reason it needs none. */
export default function HalfPunchForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/half-punches/"
      back="/payroll/half-punches"
      backLabel="Half punches"
      newTitle="Half punch"
      heading={(row) => `Half punch · ${String(row.employee_number ?? "")} ${String(row.employee_name ?? "")} · ${date(row.on as string)}`}
      permissions={{}}
      editable={() => false}
      state={(row) => (row.open ? { label: "Day to enter", tone: "bad" } : row.dismissed_at ? { label: "Dismissed", tone: "info" } : { label: "Entered", tone: "good" })}
      note={() => <p>Enter the day under Payroll &gt; Attendance with the time missed, or dismiss it with the reason the day needs no entry.</p>}
      actions={[
        { label: "Dismiss", path: "dismiss", permission: "hr.dismiss_halfpunch", when: (row) => !row.dismissed_at, done: "Dismissed",
          fields: [{ key: "reason", label: "Why no day is entered", kind: "text" }] },
        { label: "Reopen", path: "reopen", permission: "hr.dismiss_halfpunch", when: (row) => Boolean(row.dismissed_at), done: "Open again" },
      ]}
      fields={[
        { key: "employee_name", label: "Employee", readOnly: true },
        { key: "on", label: "Day", kind: "date", readOnly: true },
        { key: "time_in", label: "Punched in", kind: "time", readOnly: true },
        { key: "time_out", label: "Punched out", kind: "time", readOnly: true },
        { key: "dismissed_reason", label: "Dismissed because", readOnly: true },
      ]}
    />
  );
}
