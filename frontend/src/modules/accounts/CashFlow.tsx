import { useGet } from "../../api/hooks";
import { today } from "../../forms/fields";
import { date } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { Download, type Pair, PairCells, TwoYearHead } from "./Annual";
import { StatementHead, usePeriod } from "./Statement";

interface Line extends Pair { key: string; label: string }
interface Section extends Pair { key: string; label: string; lines: Line[] }
interface Report {
  start: string; end: string; previous_start: string; previous_end: string;
  sections: Section[]; net_change: Pair; opening_cash: Pair; closing_cash: Pair; ties: boolean;
}

const PATH = "/api/accounting/financial-statements/cash-flow/";

/** The cash-flow statement by the indirect method (AS 3), tied to cash and bank, beside the year before (L30). */
export default function CashFlow() {
  const { values, set } = usePeriod(["start", "end"], { end: today() });
  const query = { end: values.end!, ...(values.start ? { start: values.start } : {}) };
  const report = useGet<Report>(PATH, query);
  const data = report.data;
  return (
    <section className="report statement">
      <StatementHead title="Cash-flow statement" verdict={data && (
        <span className={`pill pill-${data.ties ? "done" : "bad"}`}>{data.ties ? "Ties to cash and bank" : "Does not tie to cash and bank"}</span>
      )}>
        <label className="inline">From <input type="date" value={values.start} onChange={(e) => set("start", e.target.value)} /></label>
        <label className="inline">To <input type="date" value={values.end} onChange={(e) => set("end", e.target.value)} /></label>
        <Download path={PATH} query={query} name={`cash-flow-${values.end}.xlsx`} />
      </StatementHead>
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : !data ? <div className="loading">Adding up…</div> : (
        <div className="table-wrap">
          <table>
            <TwoYearHead current={`${date(data.start)} to ${date(data.end)}`}
              previous={`${date(data.previous_start)} to ${date(data.previous_end)}`} />
            {data.sections.map((section) => (
              <tbody key={section.key}>
                <tr><th scope="rowgroup" colSpan={4}>{section.label}</th></tr>
                {section.lines.map((line) => (
                  <tr key={line.key}><td className="indent-1">{line.label}</td><td /><PairCells pair={line} /></tr>
                ))}
                <tr><th scope="row">Net cash from {section.key} activities</th><td /><PairCells pair={section} strong /></tr>
              </tbody>
            ))}
            <tfoot>
              <tr><th scope="row">Net increase / (decrease) in cash and cash equivalents</th><td /><PairCells pair={data.net_change} strong /></tr>
              <tr><th scope="row">Cash and cash equivalents at the beginning of the year</th><td /><PairCells pair={data.opening_cash} /></tr>
              <tr><th scope="row">Cash and cash equivalents at the end of the year</th><td /><PairCells pair={data.closing_cash} strong /></tr>
            </tfoot>
          </table>
          <p className="muted">Cash and cash equivalents are the bank and cash accounts net of overdrafts repayable on demand.</p>
        </div>
      )}
    </section>
  );
}
