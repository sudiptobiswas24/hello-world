import { useGet } from "../../api/hooks";
import { today } from "../../forms/fields";
import { date } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { Download, type Heading, HeadingRows, type Inferred, type Pair, PairCells, InferredList, TwoYearHead } from "./Annual";
import { StatementHead, usePeriod } from "./Statement";

interface Group extends Pair { key: string; label: string; headings: Heading[] }
interface Side extends Pair { groups: Group[] }
interface Report {
  as_of: string; previous_as_of: string; balanced: boolean;
  equity_and_liabilities: Side; assets: Side; inferred: Inferred[];
}

const PATH = "/api/accounting/financial-statements/schedule-iii-balance-sheet/";

/** The balance sheet in the form of Schedule III, Division I, beside the end of the year before (L30). */
export default function ScheduleBalanceSheet() {
  const { values, set } = usePeriod(["as_of"], { as_of: today() });
  const query = { as_of: values.as_of! };
  const report = useGet<Report>(PATH, query);
  const data = report.data;
  const ledger = `?to=${values.as_of}`;
  return (
    <section className="report statement">
      <StatementHead title="Balance sheet (Schedule III)" verdict={data && (
        <span className={`pill pill-${data.balanced ? "done" : "bad"}`}>{data.balanced ? "Balances" : "Does not balance"}</span>
      )}>
        <label className="inline">As at <input type="date" value={values.as_of} onChange={(e) => set("as_of", e.target.value)} /></label>
        <Download href={PATH} query={query} name={`balance-sheet-${values.as_of}.xlsx`} />
      </StatementHead>
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : !data ? <div className="loading">Adding up…</div> : (
        <>
          <div className="table-wrap">
            <table>
              <TwoYearHead current={`As at ${date(data.as_of)}`} previous={`As at ${date(data.previous_as_of)}`} />
              {([["I. Equity and liabilities", data.equity_and_liabilities], ["II. Assets", data.assets]] as const).map(([title, side]) => (
                <tbody key={title}>
                  <tr><th scope="rowgroup" colSpan={4}>{title}</th></tr>
                  {side.groups.map((group) => (
                    <GroupRows key={group.key} group={group} ledger={ledger} />
                  ))}
                  <tr><th scope="row">Total</th><td /><PairCells pair={side} strong /></tr>
                </tbody>
              ))}
            </table>
          </div>
          <InferredList rows={data.inferred} />
        </>
      )}
    </section>
  );
}

function GroupRows({ group, ledger }: { group: Group; ledger: string }) {
  return (
    <>
      <tr><th scope="row">{group.label}</th><td /><PairCells pair={group} strong /></tr>
      {group.headings.map((heading) => <HeadingRows key={heading.key} heading={heading} ledger={ledger} />)}
    </>
  );
}
