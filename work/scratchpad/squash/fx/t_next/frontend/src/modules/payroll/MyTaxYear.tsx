import { ReportView, type ParamDef } from "../../views/ReportView";
import { TAX_YEARS as YEARS } from "./taxYears";

type Row = Record<string, unknown> & { employee: string };
type Year = { starts: number; year: string; rows: Row[] };


const PARAMS: ParamDef[] = [{ key: "year", label: "Tax year", kind: "choice", choices: YEARS, initial: YEARS[0]?.[0], required: true }];

/** Your own tax year: what you were paid, the tax on it and what was deducted, with your certificate's Part B (O718). */
export default function MyTaxYear() {
  return (
    <ReportView<Year, Row>
      title="My tax year"
      endpoint="/api/hr/my-tax-year/"
      params={PARAMS}
      above={(data) => (data.rows.length
        ? <p><a href={`/api/hr/my-tax-year/pdf/?year=${data.starts}`} target="_blank" rel="noreferrer">Part B of your certificate for {data.year}, as a PDF</a></p>
        : null)}
      rows={(data) => data.rows.map((row) => ({ ...row, id: row.employee }))}
      columns={[
        { key: "salary_here", label: "Salary here", kind: "money", width: "10rem" },
        { key: "salary_outside", label: "Salary elsewhere", kind: "money", width: "10rem" },
        { key: "income", label: "Taxable income", kind: "money", width: "10rem" },
        { key: "tax", label: "The year's tax", kind: "money", width: "9rem" },
        { key: "deducted_here", label: "Deducted here", kind: "money", width: "9rem" },
      ]}
      empty="You were paid nothing in this tax year."
    />
  );
}
