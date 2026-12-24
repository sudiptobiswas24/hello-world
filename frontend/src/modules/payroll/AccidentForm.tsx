import { useGet } from "../../api/hooks";
import { date, dateTime } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };

const FORM_18: [string, string][] = [
  ["factory", "Name of the factory"], ["injured", "Name of the person injured"], ["employee_number", "Employee number"],
  ["esi_number", "ESI insurance number"], ["job_title", "Occupation"], ["department", "Department"],
  ["occurred_on", "Date of the accident"], ["occurred_at", "Hour of the accident"], ["place", "Place where it happened"],
  ["cause", "How it happened"], ["injury", "Nature of the injury"], ["stopped_work_on", "Day work stopped"],
  ["stopped_work_at", "Hour work stopped"], ["first_aid", "First aid and treatment"], ["witnesses", "Witnesses"],
  ["report_due_at", "Report due by"], ["reported_on", "Reported on"], ["reported_to", "Reported to"],
];

// Days and the moment the report is due, in the app's own form: they printed as the server keeps them (hr13).
const DAYS = new Set(["occurred_on", "stopped_work_on", "reported_on"]);
const shown = (key: string, value: unknown) => (DAYS.has(key) ? date(value as string)
  : key === "report_due_at" ? dateTime(value as string) : String(value));

function Form18({ id }: { id: unknown }) {
  const form = useGet<Row>(`/api/hr/accidents/${String(id)}/form18/`);
  if (!form.data) return null;
  const data = form.data;
  return (
    <section className="report">
      <h2>Form 18: report of accident or dangerous occurrence</h2>
      <dl className="pairs">
        {FORM_18.map(([key, label]) => (
          <div key={key}><dt>{label}</dt><dd>{data[key] === null || data[key] === undefined || data[key] === "" ? "-" : shown(key, data[key])}</dd></div>
        ))}
        <div><dt>Fatal</dt><dd>{data.fatal ? "Yes" : "No"}</dd></div>
        <div><dt>Dangerous occurrence</dt><dd>{data.dangerous_occurrence ? "Yes" : "No"}</dd></div>
      </dl>
    </section>
  );
}

/** An accident: drafted, reported to the Inspector on Form 18, the return to work entered, voided with a reason. */
export default function AccidentForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/accidents/"
      back="/payroll/accidents"
      backLabel="Accidents"
      newTitle="New accident"
      heading={(row) => `Accident · ${String(row.who || "nobody hurt")} · ${date(row.occurred_on as string)}`}
      permissions={{ add: "hr.add_accident", change: "hr.change_accident", delete: "hr.delete_accident" }}
      editable={(row) => row.status === "draft"}
      state={(row) => (row.status === "voided" ? { label: `Voided: ${String(row.void_reason)}`, tone: "bad" }
        : row.status === "reported" ? { label: `Reported ${date(row.reported_on as string)}`, tone: "good" } : { label: "Draft", tone: "info" })}
      note={(row) => (row && row.status !== "draft" ? <Form18 id={row.id} /> : null)}
      actions={[
        { label: "Report (Form 18)", path: "report", permission: "hr.report_accident", primary: true, when: (row) => row.status === "draft", done: "Reported",
          fields: [{ key: "reported_on", label: "Sent on", kind: "date" }, { key: "reported_to", label: "Sent to", hint: "The Inspector's office" }] },
        { label: "Returned to work", path: "returned", permission: "hr.change_accident", when: (row) => row.status === "reported" && !row.fatal,
          // An empty day takes a return entered wrongly off; "Entered" said the opposite (hr13).
          done: (result) => (result.returned_on ? "Return to work entered" : "Return to work taken off"),
          fields: [{ key: "returned_on", label: "Returned on", kind: "date", hint: "Empty takes a return entered wrongly off" }] },
        { label: "Void", path: "void", permission: "hr.void_accident", danger: true, when: (row) => row.status === "reported", done: "Voided",
          fields: [{ key: "reason", label: "Why", wide: true }] },
      ]}
      fields={[
        { key: "employee", label: "Person hurt", kind: "pick", pick: EMPLOYEE, hint: "On the rolls; otherwise name them below" },
        { key: "injured_name", label: "Name, if not on the rolls" },
        { key: "occurred_on", label: "Day", kind: "date" },
        { key: "occurred_time", label: "Time", kind: "time" },
        { key: "place", label: "Where", wide: true },
        { key: "cause", label: "How it happened", kind: "textarea", wide: true },
        { key: "injury", label: "Injury", wide: true },
        { key: "fatal", label: "Fatal", kind: "bool" },
        { key: "dangerous_occurrence", label: "Dangerous occurrence", kind: "bool" },
        { key: "stopped_work_on", label: "Work stopped on", kind: "date" },
        { key: "stopped_work_time", label: "Work stopped at", kind: "time" },
        { key: "first_aid", label: "First aid", wide: true },
        { key: "witnesses", label: "Witnesses", wide: true },
        { key: "report_within_hours", label: "Report within hours", kind: "integer", initial: 12, hint: "The state rule's hours" },
        { key: "returned_on", label: "Returned on", kind: "date", readOnly: true, existingOnly: true },
        { key: "days_lost", label: "Days lost", kind: "integer", readOnly: true, existingOnly: true },
      ]}
    />
  );
}
