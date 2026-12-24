import { date } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { daysSaid } from "./words";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };

/** A comp-off grant: a day off worked, or overtime hours taken as time off instead of pay. Voided, never edited. */
export default function CompOffForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/comp-offs/"
      back="/payroll/comp-offs"
      backLabel="Comp-off"
      newTitle="New comp-off"
      heading={(row) => `Comp-off · ${String(row.employee_number ?? "")} ${date(row.worked_on as string)}`}
      permissions={{ add: "hr.add_compoffgrant" }}
      editable={() => false}
      state={(row) => (row.voided_at ? { label: "Voided", tone: "bad" } : { label: `${daysSaid(row.days as string)}, take by ${date(row.take_by as string)}`, tone: "info" })}
      actions={[
        { label: "Void", path: "void", permission: "hr.void_compoffgrant", danger: true, when: (row) => !row.voided_at, done: "Voided" },
      ]}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true },
        { key: "worked_on", label: "Day worked", kind: "date", createOnly: true },
        { key: "earned_by", label: "Earned by", kind: "choice", createOnly: true, initial: "holiday",
          choices: [["holiday", "A holiday or weekly off worked"], ["overtime", "Overtime taken as time off"]] },
        { key: "hours", label: "Overtime hours taken off", kind: "decimal", places: 2, initial: "0", createOnly: true,
          hint: "Overtime only: these hours are then not paid as overtime" },
        { key: "note", label: "Note", createOnly: true },
        { key: "days", label: "Days earned", kind: "decimal", readOnly: true, existingOnly: true },
        { key: "take_by", label: "Take by", kind: "date", readOnly: true, existingOnly: true },
      ]}
    />
  );
}
