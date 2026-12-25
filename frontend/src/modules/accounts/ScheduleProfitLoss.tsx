import { useGet } from "../../api/hooks";
import { today } from "../../forms/fields";
import { date } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { Download, type Heading, HeadingRows, type Inferred, type Pair, PairCells, InferredList, TwoYearHead } from "./Annual";
import { StatementHead, usePeriod } from "./Statement";

interface Step extends Pair { key: string; label: string; headings: Heading[] }
interface Report {
  start: string; end: string; previous_start: string; previous_end: string;
  steps: Step[]; ties: boolean; inferred: Inferred[];
}

const PATH = "/api/accounting/financial-statements/schedule-iii-profit-and-loss/";

/** The statement of profit and loss in the form of Schedule III, Division I, beside the year before (L30). */
export default function ScheduleProfitLoss() {
  const { values, set } = usePeriod(["start", "end"], { end: today() });
  const query = { end: values.end!, ...(values.start ? { start: values.start } : {}) };
  const report = useGet<Report>(PATH, query);
  const data = report.data;
  const ledger = data ? `?from=${data.start}&to=${data.end}` : "";
  return (
    <section className="report statement">
      <StatementHead title="Statement of profit and loss (Schedule III)" verdict={data && !data.ties && (
        <span className="pill pill-bad">Does not agree with the ledger</span>
      )}>
        <label className="inline">From <input type="date" value={values.start} onChange={(e) => set("start", e.target.value)} /></label>
        <label className="inline">To <input type="date" value={values.end} onChange={(e) => set("end", e.target.value)} /></label>
        <Download href={PATH} query={query} name={`profit-and-loss-${values.end}.xlsx`} />
      </StatementHead>
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : !data ? <div className="loading">Adding up…</div> : (
        <>
          <div className="table-wrap">
            <table>
              <TwoYearHead current={`${date(data.start)} to ${date(data.end)}`}
                previous={`${date(data.previous_start)} to ${date(data.previous_end)}`} />
              <tbody>
                {data.steps.map((step) => (
                  <StepRows key={step.key} step={step} ledger={ledger} />
                ))}
              </tbody>
            </table>
          </div>
          <InferredList rows={data.inferred} />
        </>
      )}
    </section>
  );
}

function StepRows({ step, ledger }: { step: Step; ledger: string }) {
  // A step of one heading of its own name (I. Revenue from operations) lists its accounts straight under it.
  const own = step.headings.length === 1 && step.label.includes(step.headings[0]!.label);
  return (
    <>
      <tr><th scope="row">{step.label}</th><td /><PairCells pair={step} strong /></tr>
      {step.headings.map((heading) => <HeadingRows key={heading.key} heading={heading} ledger={ledger} showLabel={!own} />)}
    </>
  );
}
