import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { line: number | null; settlement?: number };
type YearRow = Record<string, unknown> & { employee: string };
/** The statement as the API makes it: the TAN and the names standing at the quarter's end, its rows, and the year's at March. */
type Statement = { tan: string; act: string; form: string; challan_form: string; rows: Row[]; year?: YearRow[] };

const PARAMS: ParamDef[] = [
  { key: "from", label: "From", kind: "date", required: true, initial: "-90" },
  { key: "to", label: "To", kind: "date", required: true, initial: "today" },
];

/** The quarter's statement of tax deducted from salary, each month's tax with the challan that paid it over (O717). */
export default function SalaryTaxReturn() {
  return (
    <ReportView<Statement, Row>
      title="Salary tax statement"
      endpoint="/api/hr/salary-tax-return/"
      params={PARAMS}
      above={(data) => (
        <p className="muted">
          {data.form} under the {data.act}, TAN {data.tan}; paid over by {data.challan_form}
          {data.year ? `; the year's figures for each person are in the tax year statements` : ""}
        </p>
      )}
      rows={(data) => data.rows.map((row) => ({ ...row, id: row.line ?? `settlement-${String(row.settlement)}` }))}
      columns={[
        { key: "month", label: "Month", width: "7rem" },
        { key: "employee", label: "Employee", width: "7rem" },
        { key: "name", label: "Name" },
        { key: "pan", label: "PAN", width: "8rem" },
        { key: "salary", label: "Salary paid", kind: "money", width: "10rem" },
        { key: "tax", label: "Tax deducted", kind: "money", width: "9rem" },
        { key: "paid_on", label: "Paid on", kind: "date", width: "8rem" },
        { key: "challan", label: "Challan", width: "10rem", render: (row) => String(row.challan || "Not paid over") },
        { key: "challan_date", label: "Deposited", kind: "date", width: "8rem" },
      ]}
      empty="No tax was deducted from salary in these dates."
    />
  );
}
