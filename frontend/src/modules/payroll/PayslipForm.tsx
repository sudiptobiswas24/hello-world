import { Link, useParams } from "react-router";

import { useRecord } from "../../api/hooks";
import { DocHeader, Sheet, Totals } from "../../forms/Document";
import { date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";

interface Line {
  component: string;
  kind: "earning" | "deduction" | "employer_cost";
  description: string;
  quantity: string | null;
  amount: string;
}

interface Slip {
  id: number;
  run: number;
  run_number: string;
  run_name: string;
  run_status: string;
  period_start: string;
  period_end: string;
  pay_date: string;
  employee: string;
  name: string;
  gross: string;
  deductions: string;
  net: string;
  employer_cost: string;
  paid: boolean;
  lines: Line[];
}

const SECTIONS: [Line["kind"], string][] = [
  ["earning", "Earnings"],
  ["deduction", "Deductions"],
  ["employer_cost", "Paid by the employer besides"],
];

/**
 * One person's slip on a pay run, line by line, back-dated arrears
 * included: what is checked before the run is posted. Read only; a slip
 * changes by working the run out again, never by an edit.
 */
export default function PayslipForm() {
  const { id } = useParams();
  const record = useRecord<Slip>("/api/hr/payslips/", id);
  const slip = record.data;
  if (record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  if (!slip) return <div className="loading">Opening…</div>;
  const run = slip.run_number || slip.run_name;
  return (
    <article className="doc">
      <DocHeader back={`/payroll/runs/${slip.run}`} backLabel={run} title="Payslip" number={`${slip.employee} ${slip.name}`}
        state={slip.paid ? "Paid" : slip.run_status === "posted" ? "Posted" : slip.run_status === "voided" ? "Voided" : "Not posted"}
        tone={slip.paid ? "done" : slip.run_status === "voided" ? "cancelled" : "draft"}>
        <a className="btn" href={`/api/hr/payslips/${slip.id}/pdf/`} target="_blank" rel="noreferrer">PDF</a>
      </DocHeader>
      <Sheet>
        <p>
          On <Link to={`/payroll/runs/${slip.run}`}>{run}</Link>, for work from {date(slip.period_start)} to {date(slip.period_end)},
          paid on {date(slip.pay_date)}.
        </p>
        {SECTIONS.map(([kind, title]) => {
          const lines = slip.lines.filter((line) => line.kind === kind);
          return lines.length === 0 ? null : (
            <div className="lines" key={kind}>
              <table aria-label={title}>
                <thead><tr><th scope="col">{title}</th><th scope="col">Component</th><th scope="col" className="k-money">Quantity</th><th scope="col" className="k-money">Amount</th></tr></thead>
                <tbody>
                  {lines.map((line, at) => (
                    <tr key={`${line.component}-${at}`}>
                      <td>{line.description}</td>
                      <td>{line.component}</td>
                      <td className="k-money">{line.quantity === null ? "" : quantity(line.quantity)}</td>
                      <td className="k-money">{money(line.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        })}
        <Totals rows={[["Gross", slip.gross], ["Deductions", slip.deductions], ["Net pay", slip.net, true], ["Employer cost", slip.employer_cost]]} />
      </Sheet>
    </article>
  );
}
