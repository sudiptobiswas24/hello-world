import { useSearchParams } from "react-router";

import { useGet } from "../../api/hooks";
import { today } from "../../forms/fields";
import { money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";

interface Row {
  key: string;
  revenue: string;
  cost: string;
  margin: string;
  margin_percent: string | null;
}

interface Report { rows: Row[]; total: Row }

const GROUPS: [string, string][] = [["customer", "Customer"], ["item", "Product"], ["month", "Month"]];

/** The first of the plant's own month. */
function monthStart(): string {
  return `${today().slice(0, 7)}-01`;
}

const percent = (value: string | null) => (value === null ? "—" : `${quantity(value, 2)}%`);

/**
 * Sold less what it cost, by customer, product or month, in rupees: revenue
 * as the invoices booked it, cost as the deliveries took it off the shelf.
 * Dated as the books date them, so a load shipped on the 31st and billed on
 * the 1st puts its cost and its revenue in different months.
 */
export default function Margins() {
  const [params, setParams] = useSearchParams();
  const groupBy = params.get("group_by") ?? "customer";
  const from = params.get("from") ?? monthStart();
  const to = params.get("to") ?? "";
  const report = useGet<Report>("/api/web/margins/", { group_by: groupBy, from, to });

  const set = (key: string, value: string) => setParams((current) => {
    const next = new URLSearchParams(current);
    if (value) next.set(key, value);
    else next.delete(key);
    return next;
  });

  const rows = report.data?.rows ?? [];
  const total = report.data?.total;

  return (
    <section className="report">
      <header className="list-head">
        <h1>Margin</h1>
        <div className="segmented" role="group" aria-label="Group by">
          {GROUPS.map(([key, label]) => (
            <button key={key} type="button" className={groupBy === key ? "on" : undefined} aria-pressed={groupBy === key} onClick={() => set("group_by", key)}>{label}</button>
          ))}
        </div>
        <label className="inline">From <input type="date" value={from} onChange={(e) => set("from", e.target.value)} /></label>
        <label className="inline">To <input type="date" value={to} onChange={(e) => set("to", e.target.value)} /></label>
      </header>
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th scope="col">{GROUPS.find(([key]) => key === groupBy)?.[1]}</th><th scope="col" className="k-money">Sold</th><th scope="col" className="k-money">Cost</th><th scope="col" className="k-money">Margin</th><th scope="col" className="k-quantity">Margin %</th></tr></thead>
            <tbody>
              {report.isPending ? <tr className="skeleton"><td colSpan={5}><span /></td></tr> : rows.map((row) => (
                <tr key={row.key}>
                  <td>{row.key}</td>
                  <td className="k-money">{money(row.revenue)}</td>
                  <td className="k-money">{money(row.cost)}</td>
                  <td className="k-money">{money(row.margin)}</td>
                  <td className="k-quantity">{percent(row.margin_percent)}</td>
                </tr>
              ))}
            </tbody>
            {total && rows.length > 0 && (
              <tfoot><tr><th scope="row">Total</th><td className="k-money">{money(total.revenue)}</td><td className="k-money">{money(total.cost)}</td><td className="k-money">{money(total.margin)}</td><td className="k-quantity">{percent(total.margin_percent)}</td></tr></tfoot>
            )}
          </table>
          {report.data && rows.length === 0 && <div className="empty"><p>Nothing sold or shipped in this period.</p></div>}
        </div>
      )}
    </section>
  );
}
