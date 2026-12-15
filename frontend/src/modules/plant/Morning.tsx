import { useSearchParams } from "react-router";

import { useGet } from "../../api/hooks";
import { today } from "../../forms/fields";
import { count, date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";

interface Owed { customer: string; amount: string; oldest_days: number }
interface Late { customer: string; lines: number; since: string; days_late: number }
interface Margin { key: string; revenue: string; cost: string; margin: string; margin_percent: string | null }
interface Section { id: string; code: string; name: string; unit: string; kg: string | null; waste_percent: string | null; kwh_per_kg: string | null }

interface Pack {
  day: string;
  dispatch: { loads: number; kg: string; unweighed: string[]; billed: string };
  production: Section[];
  cash: { accounts: { account: string; balance: string }[]; total: string };
  collections: { count: number; amount: string };
  overdue: { total: string; customers: number; top: Owed[] };
  late: { lines: number; customers: number; top: Late[] };
  month: { from: string; total: Margin; customers: Margin[] };
}

/** The plant's day before `day`, as the plant writes a date. */
function dayBefore(day: string): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) - 86_400_000).toISOString().slice(0, 10);
}

const percent = (value: string | null) => (value === null ? "—" : `${quantity(value, 2)}%`);

/**
 * The managing director's morning: what the plant did yesterday and where
 * the money stands, every figure the one another screen shows. The same
 * lines go out in the six o'clock mail.
 */
export default function Morning() {
  const [params, setParams] = useSearchParams();
  const day = params.get("day") ?? dayBefore(today());
  const report = useGet<Pack>("/api/web/management/", { day });
  const pack = report.data;
  const made = pack ? pack.production.filter((row) => row.kg !== null) : [];

  return (
    <section className="report">
      <header className="list-head">
        <h1>The plant yesterday</h1>
        <label className="inline">Day <input type="date" value={day} onChange={(e) => setParams(e.target.value ? { day: e.target.value } : {})} /></label>
      </header>
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : (
        <>
          <div className="tiles">
            <div className="tile"><span>Dispatched</span><strong>{pack ? `${quantity(pack.dispatch.kg, 0)} kg` : "…"}</strong>
              <small>{pack ? `${count(pack.dispatch.loads)} load(s)` : ""}</small></div>
            <div className="tile"><span>Billed</span><strong>{pack ? money(pack.dispatch.billed) : "…"}</strong></div>
            <div className="tile"><span>Collected</span><strong>{pack ? money(pack.collections.amount) : "…"}</strong>
              <small>{pack ? `${count(pack.collections.count)} receipt(s)` : ""}</small></div>
            <div className="tile"><span>Cash and bank</span><strong>{pack ? money(pack.cash.total) : "…"}</strong></div>
            <div className="tile bad"><span>Overdue</span><strong>{pack ? money(pack.overdue.total) : "…"}</strong>
              <small>{pack ? `${count(pack.overdue.customers)} customer(s)` : ""}</small></div>
            <div className="tile bad"><span>Lines late</span><strong>{pack ? count(pack.late.lines) : "…"}</strong>
              <small>{pack ? `${count(pack.late.customers)} customer(s)` : ""}</small></div>
            <div className="tile"><span>Month's margin</span><strong>{pack ? money(pack.month.total.margin) : "…"}</strong>
              <small>{pack ? `${percent(pack.month.total.margin_percent)} of ${money(pack.month.total.revenue)}` : ""}</small></div>
          </div>
          {pack && pack.dispatch.unweighed.length > 0 && (
            <p className="hint">Not in the weight: {pack.dispatch.unweighed.join(", ")}, which nothing converts to kilogrammes.</p>
          )}

          <h2>Made</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Section</th><th scope="col" className="k-quantity">kg</th><th scope="col" className="k-quantity">Waste %</th><th scope="col" className="k-quantity">kWh a kg</th></tr></thead>
              <tbody>
                {made.map((row) => (
                  <tr key={row.id}>
                    <td>{row.code} · {row.name}</td>
                    <td className="k-quantity">{quantity(row.kg, 0)}</td>
                    <td className="k-quantity">{row.waste_percent === null ? "" : quantity(row.waste_percent, 2)}</td>
                    <td className="k-quantity">{row.kwh_per_kg === null ? "" : quantity(row.kwh_per_kg, 3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {pack && made.length === 0 && <div className="empty"><p>Nothing weighed off the floor on {date(pack.day)}.</p></div>}
          </div>

          <h2>Overdue, the most first</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Customer</th><th scope="col" className="k-quantity">Oldest, days late</th><th scope="col" className="k-money">Overdue</th></tr></thead>
              <tbody>
                {pack?.overdue.top.map((row) => (
                  <tr key={row.customer}><td>{row.customer}</td><td className="k-quantity">{row.oldest_days}</td><td className="k-money">{money(row.amount)}</td></tr>
                ))}
              </tbody>
            </table>
            {pack && pack.overdue.top.length === 0 && <div className="empty"><p>No customer is overdue.</p></div>}
          </div>

          <h2>Late orders</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Customer</th><th scope="col" className="k-quantity">Lines</th><th scope="col">Promised</th><th scope="col" className="k-quantity">Days late</th></tr></thead>
              <tbody>
                {pack?.late.top.map((row) => (
                  <tr key={row.customer}><td>{row.customer}</td><td className="k-quantity">{row.lines}</td><td>{date(row.since)}</td><td className="k-quantity">{row.days_late}</td></tr>
                ))}
              </tbody>
            </table>
            {pack && pack.late.top.length === 0 && <div className="empty"><p>Nothing promised is late.</p></div>}
          </div>

          <h2>This month so far</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Customer</th><th scope="col" className="k-money">Sold</th><th scope="col" className="k-money">Cost</th><th scope="col" className="k-money">Margin</th><th scope="col" className="k-quantity">Margin %</th></tr></thead>
              <tbody>
                {pack?.month.customers.map((row) => (
                  <tr key={row.key}><td>{row.key}</td><td className="k-money">{money(row.revenue)}</td><td className="k-money">{money(row.cost)}</td><td className="k-money">{money(row.margin)}</td><td className="k-quantity">{percent(row.margin_percent)}</td></tr>
                ))}
              </tbody>
            </table>
            {pack && pack.month.customers.length === 0 && <div className="empty"><p>Nothing sold or shipped this month yet.</p></div>}
          </div>

          <h2>Cash and bank at the close</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Account</th><th scope="col" className="k-money">Balance</th></tr></thead>
              <tbody>
                {pack?.cash.accounts.map((row) => (
                  <tr key={row.account}><td>{row.account}</td><td className="k-money">{money(row.balance)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
