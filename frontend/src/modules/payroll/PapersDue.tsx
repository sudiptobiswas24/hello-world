import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: string };

const PARAMS: ParamDef[] = [{ key: "as_of", label: "As of", kind: "date", initial: "today" }];

/** Papers and courses of people in service that have lapsed or lapse soon: the morning check's list. */
export default function PapersDue() {
  return (
    <ReportView<Row[], Row>
      title="Papers and training lapsing"
      endpoint="/api/hr/employee-documents/due/"
      params={PARAMS}
      rows={(data) => data}
      columns={[
        { key: "employee_number", label: "No.", width: "6rem" },
        { key: "employee_name", label: "Name" },
        { key: "kind", label: "What", width: "16rem" },
        { key: "what", label: "Number or course" },
        { key: "lapses", label: "Lapses", kind: "date", width: "8rem" },
      ]}
      empty="Nothing lapses within its reminder days."
    />
  );
}
