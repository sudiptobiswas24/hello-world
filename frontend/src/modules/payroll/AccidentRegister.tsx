import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

const PARAMS: ParamDef[] = [
  { key: "start", label: "From", kind: "date", required: true, initial: "-365" },
  { key: "end", label: "To", kind: "date", required: true, initial: "today" },
];

/** The register of accidents and dangerous occurrences, read off the reports. */
export default function AccidentRegister() {
  return (
    <ReportView<Row[], Row>
      title="Register of accidents"
      endpoint="/api/hr/accident-register/"
      params={PARAMS}
      rows={(data) => data}
      columns={[
        { key: "occurred_on", label: "Day", kind: "date", width: "8rem" },
        { key: "who", label: "Person hurt" },
        { key: "place", label: "Where" },
        { key: "injury", label: "Injury" },
        { key: "fatal", label: "", width: "9rem", render: (row) => (row.fatal ? "Fatal" : row.dangerous_occurrence ? "Dangerous occurrence" : "") },
        { key: "reported_on", label: "Reported", kind: "date", width: "8rem" },
        { key: "late", label: "", width: "4rem", render: (row) => (row.late ? "Late" : "") },
        { key: "returned_on", label: "Returned", kind: "date", width: "8rem" },
        { key: "days_lost", label: "Days lost", width: "6rem", render: (row) => (row.days_lost === null ? "" : String(row.days_lost)) },
        { key: "status", label: "", width: "10rem", render: (row) => (row.status === "voided" ? `Voided: ${String(row.void_reason)}` : "") },
      ]}
      empty="No accident was reported in these dates."
    />
  );
}
