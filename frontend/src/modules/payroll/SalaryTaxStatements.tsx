import { ReportView, type ParamDef } from "../../views/ReportView";
import { TAX_YEARS as YEARS } from "./taxYears";

type Row = Record<string, unknown> & { employee: string };
/** Each person's tax year, as the certificate's Part B and the fourth quarter's annexure read it; the certificate named by the API. */
type Year = { certificate: string; act: string; year: string; starts: number; rows: Row[] };


const PARAMS: ParamDef[] = [{ key: "year", label: "Tax year", kind: "choice", choices: YEARS, initial: YEARS[0]?.[0], required: true }];

/** Each person's tax year: salary here and outside, deductions, the taxable income, the year's tax, what was deducted (O717). */
export default function SalaryTaxStatements() {
  return (
    <ReportView<Year, Row>
      title="Tax year statements"
      endpoint="/api/hr/salary-tax-statements/"
      params={PARAMS}
      above={(data) => <p className="muted">Each person's {data.year} as {data.certificate}, Part B, under the {data.act}, reads it</p>}
      rows={(data) => data.rows.map((row) => ({ ...row, id: row.employee, starts: data.starts }))}
      columns={[
        { key: "employee", label: "Employee", width: "7rem" },
        { key: "name", label: "Name" },
        { key: "pan", label: "PAN", width: "8rem" },
        { key: "regime", label: "Regime", width: "5rem" },
        { key: "salary_here", label: "Salary here", kind: "money", width: "9rem" },
        { key: "salary_outside", label: "Salary elsewhere", kind: "money", width: "9rem" },
        { key: "income", label: "Taxable income", kind: "money", width: "9rem" },
        { key: "tax", label: "Year's tax", kind: "money", width: "8rem" },
        { key: "deducted_here", label: "Deducted here", kind: "money", width: "9rem" },
        { key: "deducted_outside", label: "Deducted elsewhere", kind: "money", width: "9rem" },
        // Part B on paper, as the person is given it (O718).
        { key: "certificate", label: "Part B", width: "6rem", render: (row) => (
          <a href={`/api/hr/salary-tax-statements/certificate/?year=${String(row.starts)}&employee=${String(row.employee_id)}`}
            target="_blank" rel="noreferrer">PDF</a>) },
      ]}
      empty="Nobody was paid in this tax year."
    />
  );
}
