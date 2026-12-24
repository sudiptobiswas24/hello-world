import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { DOCUMENT_KINDS } from "./EmployeeDocuments";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };

/** One paper of a person's. Renewed, not edited forward: the renewal is its own record and this one points to it. */
export default function EmployeeDocumentForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/employee-documents/"
      back="/payroll/employee-documents"
      backLabel="Employee papers"
      newTitle="New paper"
      heading={(row) => `${String(row.employee_number ?? "")} ${String(row.employee_name ?? "")} · ${DOCUMENT_KINDS.find(([value]) => value === row.kind)?.[1] ?? ""}`}
      permissions={{ add: "hr.add_employeedocument", change: "hr.change_employeedocument", delete: "hr.delete_employeedocument" }}
      editable={(row) => !row.renewed_by}
      state={(row) => (row.state === "renewed" ? { label: "Renewed", tone: "info" } : row.state === "lapsed" ? { label: "Lapsed", tone: "bad" }
        : row.state === "due" ? { label: "To renew", tone: "bad" } : { label: "Valid", tone: "good" })}
      actions={[
        { label: "Renew", path: "renew", permission: "hr.add_employeedocument", primary: true, when: (row) => !row.renewed_by && Boolean(row.expires_on),
          done: "Renewed", then: (result) => `/payroll/employee-documents/${String(result.id)}`,
          fields: [
            { key: "issued_on", label: "Issued on", kind: "date" },
            { key: "expires_on", label: "Lapses on", kind: "date" },
            { key: "number", label: "Number, if it changed" },
          ] },
      ]}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true },
        { key: "kind", label: "Paper", kind: "choice", choices: DOCUMENT_KINDS, createOnly: true, initial: "medical_fitness" },
        { key: "number", label: "Number" },
        { key: "issued_by", label: "Issued by", hint: "The office, or the certifying surgeon" },
        { key: "issued_on", label: "Issued on", kind: "date" },
        { key: "expires_on", label: "Lapses on", kind: "date", hint: "Empty for a paper that does not lapse" },
        { key: "remind_days", label: "Remind days before", kind: "integer", initial: 30 },
        { key: "note", label: "Note", wide: true },
      ]}
    />
  );
}
