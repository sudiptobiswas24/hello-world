import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

export const TRAINING_KINDS: [string, string][] = [
  ["induction", "Induction"], ["safety", "Safety"], ["first_aid", "First aid"], ["fire", "Fire fighting"],
  ["machine", "Machine or equipment"], ["skill", "Skill"], ["other", "Other"],
];

const columns: Column<Row>[] = [
  { key: "employee_number", label: "No.", width: "6rem" },
  { key: "employee_name", label: "Name" },
  { key: "course", label: "Course" },
  { key: "kind", label: "Kind", width: "10rem", render: (row) => TRAINING_KINDS.find(([value]) => value === row.kind)?.[1] ?? String(row.kind) },
  { key: "trained_on", label: "On", kind: "date", width: "8rem" },
  { key: "hours", label: "Hours", width: "5rem" },
  { key: "valid_until", label: "Holds until", kind: "date", width: "8rem" },
];

/** The courses each person attended: induction, safety, first aid, a machine's. */
export default function TrainingRecords() {
  return (
    <ListView<Row>
      title="Training"
      noun={["course", "courses"]}
      endpoint="/api/hr/training/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/training/${row.id}`}
      create={{ href: "/payroll/training/new", permission: "hr.add_trainingrecord" }}
    />
  );
}
