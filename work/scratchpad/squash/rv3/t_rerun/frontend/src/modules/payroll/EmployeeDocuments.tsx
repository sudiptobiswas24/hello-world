import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const STATES: Record<string, string> = { valid: "Valid", due: "To renew", lapsed: "Lapsed", renewed: "Renewed" };

const columns: Column<Row>[] = [
  { key: "employee_number", label: "No.", width: "6rem" },
  { key: "employee_name", label: "Name" },
  { key: "kind", label: "Paper", width: "14rem", render: (row) => DOCUMENT_KINDS.find(([value]) => value === row.kind)?.[1] ?? String(row.kind) },
  { key: "number", label: "Number", width: "10rem" },
  { key: "issued_on", label: "Issued", kind: "date", width: "8rem" },
  { key: "expires_on", label: "Lapses", kind: "date", width: "8rem" },
  { key: "state", label: "", width: "7rem", render: (row) => STATES[String(row.state)] ?? "" },
];

export const DOCUMENT_KINDS: [string, string][] = [
  ["aadhaar", "Aadhaar"], ["pan", "PAN card"], ["passport", "Passport"], ["driving_licence", "Driving licence"],
  ["medical_fitness", "Certificate of medical fitness"], ["age_certificate", "Certificate of age"], ["other", "Other"],
];

/** Each person's papers: identity, licences and certificates of fitness, with when each lapses. */
export default function EmployeeDocuments() {
  return (
    <ListView<Row>
      title="Employee papers"
      noun={["paper", "papers"]}
      endpoint="/api/hr/employee-documents/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/employee-documents/${row.id}`}
      create={{ href: "/payroll/employee-documents/new", permission: "hr.add_employeedocument" }}
    />
  );
}
