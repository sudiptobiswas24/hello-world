import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { type ApiError, request } from "../../api/client";
import { today } from "../../forms/fields";
import { count, date, money } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { Download } from "./Annual";
import { StatementHead, usePeriod } from "./Statement";

interface Line { account_id: number; code: string; name: string; party: string; description: string; debit: string; credit: string }
interface Entry { id: number; date: string; reference: string; memo: string; lines: Line[] }
interface DayBookReply { debit: string; credit: string; balanced: boolean; entries: Entry[] }

const PATH = "/api/accounting/financial-statements/day-book/";
const SIZE = 50;

/** Every posted entry in a window, oldest first, with its lines: the books as they were written (L30). */
export default function DayBook() {
  const { values, set } = usePeriod(["from", "to", "page"], { from: today(), to: today() });
  const page = Math.max(1, Number(values.page) || 1);
  const window = { from: values.from!, to: values.to! };
  const query = { ...window, page: String(page), page_size: String(SIZE) };
  const book = useQuery<{ body: DayBookReply; total: number }, ApiError>({
    queryKey: ["day-book", query],
    queryFn: async ({ signal }) => {
      const reply = await request<DayBookReply>(PATH, { query, signal });
      return { body: reply.data, total: Number(reply.headers.get("X-Total-Count") ?? 0) };
    },
    placeholderData: (previous) => previous,
  });
  const data = book.data?.body;
  const total = book.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / SIZE));
  // One write: a new window starts again at its first page.
  const move = (key: string, value: string) => set({ [key]: value, page: "" });
  return (
    <section className="report">
      <StatementHead title="Day book" verdict={data && (
        <span className={`pill pill-${data.balanced ? "done" : "bad"}`}>{data.balanced ? "Debits equal credits" : "Debits and credits differ"}</span>
      )}>
        <label className="inline">From <input type="date" value={values.from} onChange={(e) => move("from", e.target.value)} /></label>
        <label className="inline">To <input type="date" value={values.to} onChange={(e) => move("to", e.target.value)} /></label>
        <Download path={PATH} query={window} name={`day-book-${values.from}-${values.to}.xlsx`} />
      </StatementHead>
      {book.isError ? <ErrorPanel error={book.error} retry={() => void book.refetch()} /> : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th scope="col">Date</th><th scope="col">Entry</th><th scope="col">Account</th><th scope="col">Particulars</th>
                <th scope="col" className="k-money">Debit</th><th scope="col" className="k-money">Credit</th></tr>
            </thead>
            <tbody>
              {!data ? <tr className="skeleton"><td colSpan={6}><span /></td></tr> : data.entries.flatMap((entry) => entry.lines.map((line, n) => (
                <tr key={`${entry.id}-${n}`}>
                  <td>{n === 0 ? date(entry.date) : ""}</td>
                  <td>{n === 0 ? <Link to={`/accounts/journals/${entry.id}`}>{entry.reference || `#${entry.id}`}</Link> : ""}</td>
                  <td><Link to={`/accounts/chart/${line.account_id}?from=${values.from}&to=${values.to}`}>{line.code}</Link> {line.name}</td>
                  <td>{line.description || (n === 0 ? entry.memo : "")}{line.party ? ` (${line.party})` : ""}</td>
                  <td className="k-money">{money(line.debit)}</td>
                  <td className="k-money">{money(line.credit)}</td>
                </tr>
              )))}
            </tbody>
            {data && (
              <tfoot><tr><th colSpan={4} scope="row">Total for the window</th>
                <td className="k-money">{money(data.debit)}</td><td className="k-money">{money(data.credit)}</td></tr></tfoot>
            )}
          </table>
          {data && data.entries.length === 0 && <div className="empty"><p>Nothing posted in this window.</p></div>}
        </div>
      )}
      <footer className="pager">
        <span className="count">{count(total)} entries</span>
        <button type="button" className="btn" disabled={page <= 1} onClick={() => set("page", String(page - 1))}>Earlier</button>
        <span>{page} of {pages}</span>
        <button type="button" className="btn" disabled={page >= pages} onClick={() => set("page", String(page + 1))}>Later</button>
      </footer>
    </section>
  );
}
