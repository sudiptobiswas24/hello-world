import { useGet } from "../../api/hooks";
import { today } from "../../forms/fields";
import { date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { StatementHead, usePeriod } from "../accounts/Statement";

type Amounts = Record<string, string>;
interface MusterRow { employee: string; name: string; marks: string[]; present: string; absent: string; leave: string; off: string; unmarked: string }
interface WagesRow { employee: string; name: string; run: string; period: string; days_paid: string | null; earnings: Amounts; gross: string; deductions: Amounts; net: string; paid_on: string | null }
interface OvertimeRow { employee: string; name: string; on: string; hours: string; taken_off: string; quarter_to_date: string }
interface Totals { present?: string; leave?: string; absent?: string; unmarked?: string; earnings?: Amounts; gross?: string; deductions?: Amounts; net?: string; hours?: string; taken_off?: string; paid?: string }
interface Register { kind: string; month: string; days?: string[]; rows: (MusterRow | WagesRow | OvertimeRow)[]; paid?: { employee: string; amount: string }[]; totals?: Totals }

/** Hours of overtime, always at the two places the register keeps them: "0" read beside "2.00" (hr11). */
const hours = (value: string | null | undefined) => money(value);
const pairs = (amounts: Amounts) => Object.entries(amounts).map(([code, amount]) => `${code} ${money(amount)}`).join(", ");

/** The month's muster roll, register of wages and register of overtime, read off attendance and posted runs (L35). */
export default function LabourRegisters() {
  const { values, set } = usePeriod(["kind", "month"], { kind: "muster", month: today().slice(0, 7) });
  const report = useGet<Register>("/api/hr/labour-registers/", { kind: values.kind!, month: values.month! });
  const data = report.data;
  return (
    <section className="report">
      <StatementHead title="Muster roll, wages and overtime">
        <label className="inline">Register <select value={values.kind} onChange={(e) => set("kind", e.target.value)}>
          <option value="muster">Muster roll</option>
          <option value="wages">Register of wages</option>
          <option value="overtime">Register of overtime</option>
        </select></label>
        <label className="inline">Month <input type="month" value={values.month} onChange={(e) => set("month", e.target.value)} /></label>
      </StatementHead>
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : (
        <div className="table-wrap">
          {data && data.kind === "muster" && (
            <table>
              <thead><tr><th scope="col">Employee</th>{(data.days ?? []).map((day) => <th scope="col" key={day}>{day.slice(8)}</th>)}
                <th scope="col">Present</th><th scope="col">Leave</th><th scope="col">Absent</th><th scope="col">Unmarked</th></tr></thead>
              <tbody>{(data.rows as MusterRow[]).map((row) => (
                <tr key={row.employee}><td><strong>{row.employee}</strong> {row.name}</td>
                  {row.marks.map((mark, at) => <td key={at}>{mark}</td>)}
                  <td>{quantity(row.present)}</td><td>{quantity(row.leave)}</td><td>{quantity(row.absent)}</td><td>{quantity(row.unmarked)}</td></tr>
              ))}</tbody>
              {data.totals && data.rows.length > 0 && (
                <tfoot><tr><th scope="row" colSpan={1 + (data.days ?? []).length}>Total</th>
                  <td>{quantity(data.totals.present)}</td><td>{quantity(data.totals.leave)}</td><td>{quantity(data.totals.absent)}</td><td>{quantity(data.totals.unmarked)}</td></tr></tfoot>
              )}
            </table>
          )}
          {data && data.kind === "wages" && (
            <table>
              <thead><tr><th scope="col">Employee</th><th scope="col">Run</th><th scope="col">Days paid</th><th scope="col">Earnings</th>
                <th scope="col" className="k-money">Gross</th><th scope="col">Deductions</th><th scope="col" className="k-money">Net</th><th scope="col">Paid on</th></tr></thead>
              <tbody>{(data.rows as WagesRow[]).map((row) => (
                <tr key={`${row.employee}-${row.run}`}><td><strong>{row.employee}</strong> {row.name}</td><td>{row.run}</td>
                  <td>{row.days_paid ?? ""}</td><td>{pairs(row.earnings)}</td><td className="k-money">{money(row.gross)}</td>
                  <td>{pairs(row.deductions)}</td><td className="k-money">{money(row.net)}</td><td>{row.paid_on ? date(row.paid_on) : "Not paid"}</td></tr>
              ))}</tbody>
              {data.totals && data.rows.length > 0 && (
                <tfoot><tr><th scope="row" colSpan={3}>Total</th><td>{pairs(data.totals.earnings ?? {})}</td><td className="k-money">{money(data.totals.gross)}</td>
                  <td>{pairs(data.totals.deductions ?? {})}</td><td className="k-money">{money(data.totals.net)}</td><td /></tr></tfoot>
              )}
            </table>
          )}
          {data && data.kind === "overtime" && (
            <>
              <table>
                <thead><tr><th scope="col">Employee</th><th scope="col">Day</th><th scope="col">Hours</th><th scope="col">Taken as time off</th><th scope="col">Quarter so far</th></tr></thead>
                <tbody>{(data.rows as OvertimeRow[]).map((row) => (
                  <tr key={`${row.employee}-${row.on}`}><td><strong>{row.employee}</strong> {row.name}</td><td>{date(row.on)}</td>
                    <td>{hours(row.hours)}</td><td>{hours(row.taken_off)}</td><td>{hours(row.quarter_to_date)}</td></tr>
                ))}</tbody>
                {data.totals && data.rows.length > 0 && (
                  <tfoot><tr><th scope="row" colSpan={2}>Total</th><td>{hours(data.totals.hours)}</td><td>{hours(data.totals.taken_off)}</td><td /></tr></tfoot>
                )}
              </table>
              <p>Overtime paid by the month's posted runs: {(data.paid ?? []).map((row) => `${row.employee} ${money(row.amount)}`).join("; ") || "none"}
                {(data.paid ?? []).length > 1 && `; ${money(data.totals?.paid)} in all`}.</p>
            </>
          )}
          {data && data.rows.length === 0 && <div className="empty"><p>Nothing in this register for the month.</p></div>}
        </div>
      )}
    </section>
  );
}
