import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { TRAINING_KINDS } from "./TrainingRecords";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };

/** A course one person attended. */
export default function TrainingForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/training/"
      back="/payroll/training"
      backLabel="Training"
      newTitle="New training record"
      heading={(row) => `${String(row.course ?? "")} · ${String(row.employee_number ?? "")} ${String(row.employee_name ?? "")}`}
      permissions={{ add: "hr.add_trainingrecord", change: "hr.change_trainingrecord", delete: "hr.delete_trainingrecord" }}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true },
        { key: "kind", label: "Kind", kind: "choice", choices: TRAINING_KINDS, initial: "safety" },
        { key: "course", label: "Course", wide: true },
        { key: "trained_on", label: "On", kind: "date" },
        { key: "hours", label: "Hours", kind: "decimal", places: 2 },
        { key: "trainer", label: "Trainer" },
        { key: "valid_until", label: "Holds until", kind: "date", hint: "For a course that lapses" },
        { key: "note", label: "Note", wide: true },
      ]}
    />
  );
}
