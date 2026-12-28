import { useState } from "react";
import { Link } from "react-router";

import { useAct, useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ActionButton } from "../../forms/Document";
import { Field, today } from "../../forms/fields";
import { aboveZero } from "../../lib/decimal";
import { count, date, dateTime, money } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { StatementHead, usePeriod } from "../accounts/Statement";

interface Entry {
  id: number; line: number; deductor: string; tan: string; section: string; transaction_date: string; status: string;
  status_label: string; credited: boolean; deducted: string; deposited: string;
}
interface Deduction {
  id: number; invoice: number; invoice_number: string; customer_name: string; section: string; amount: string; date: string;
  confirmed_on: string | null;
}
interface Statement { id: number; made_on: string; file_name: string; kept_on: string; current: boolean; entries: number }
interface Report {
  financial_year: string;
  statement: { id: number; made_on: string; pan: string; assessee: string; file_name: string; kept_on: string; kept_by: string } | null;
  statements: Statement[];
  matched: { match: number; matched_on: string; by_hand: boolean; entry: Entry; deduction: Deduction }[];
  entries_unmatched: { entry: Entry; why: string }[];
  books_unmatched: { deduction: Deduction; why: string }[];
  undone: { match: number; undone_on: string; reason: string; entry: Entry; deduction: Deduction }[];
  totals: { credited: string; matched: string; not_credited: string; not_in_books: string; not_in_26as: string };
}

const STATEMENTS = "/api/gst/form26as/";
const MATCHES = "/api/gst/form26as-matches/";

/** The financial year a day falls in, as the API names it: 2026-27 from 1 April 2026 to 31 March 2027. */
export function yearOf(day: string): string {
  const year = Number(day.slice(0, 4));
  const first = Number(day.slice(5, 7)) >= 4 ? year : year - 1;
  return `${first}-${String((first + 1) % 100).padStart(2, "0")}`;
}

function deductionLabel(row: Deduction): string {
  return `${row.customer_name} · ${row.invoice_number} · ${row.section} ${money(row.amount)} on ${date(row.date)}`;
}

/** Undo one match: the reason is asked first, and the server keeps it with the match. */
function Undo({ match, line }: { match: number; line: number }) {
  const act = useAct();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  if (!open) return <button type="button" className="btn" onClick={() => setOpen(true)}>Undo</button>;
  return (
    <span className="inline">
      <input aria-label={`Why line ${line}'s match is undone`} value={reason} onChange={(event) => setReason(event.target.value)} />
      <ActionButton danger pending={act.pending} disabled={!reason.trim()}
        onClick={() => void act.run("POST", `${MATCHES}${match}/undo/`, { reason }, { done: `Line ${line}'s match undone` })}>
        Undo the match
      </ActionButton>
    </span>
  );
}

/** Pair an entry with a deduction a person names: the server refuses, saying which differs, where they do not agree. */
function HandMatch({ entry, books }: { entry: Entry; books: Deduction[] }) {
  const act = useAct();
  const same = books.find((row) => row.amount === entry.deducted);
  const [chosen, setChosen] = useState<string>(same ? String(same.id) : "");
  if (!entry.credited || books.length === 0) return null;
  return (
    <span className="inline">
      <select aria-label={`Deduction for line ${entry.line}`} value={chosen} onChange={(event) => setChosen(event.target.value)}>
        <option value="">Choose a deduction…</option>
        {books.map((row) => <option key={row.id} value={String(row.id)}>{deductionLabel(row)}</option>)}
      </select>
      <ActionButton pending={act.pending} disabled={!chosen}
        onClick={() => void act.run("POST", `${MATCHES}hand/`, { entry: entry.id, deduction: Number(chosen) }, { done: `Line ${entry.line} matched` })}>
        Match
      </ActionButton>
    </span>
  );
}

/**
 * Form 26AS against the TDS customers deducted. The file is TRACES' text download (or the same layout as CSV), kept
 * whole and matched by the deductor's TAN (a customer's in the TAN register), the section and the tax: a match
 * confirms the deduction, and is undone in words, never deleted. A later 26AS of the year carries the matches.
 */
export default function Form26as() {
  const { can } = useAccess();
  const { values, set } = usePeriod(["year"], { year: yearOf(today()) });
  const year = values.year!;
  const report = useGet<Report>(`${STATEMENTS}reconcile/`, { financial_year: year });
  const act = useAct<{ matched: number; made_on: string }>();
  const again = useAct<{ matched: number }>();
  const [text, setText] = useState("");
  const [fileName, setFileName] = useState("");
  const data = report.data;
  const mayKeep = can("gst.add_form26as");
  const mayMatch = can("gst.add_form26asmatch");
  const mayUndo = can("gst.change_form26asmatch");

  const read = (file: File | undefined) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => { setText(String(reader.result ?? "")); setFileName(file.name); };
    reader.readAsText(file, "utf-8");
  };
  const send = async () => {
    const outcome = await act.run("POST", `${STATEMENTS}upload/`, { financial_year: year, text, file_name: fileName },
      { done: (kept) => `Form 26AS made on ${date(kept.made_on)} kept: ${count(kept.matched)} matched` });
    if (outcome.ok) { setText(""); setFileName(""); }
  };

  return (
    <section className="report statement">
      <StatementHead title="Form 26AS against TDS by customers">
        <label className="inline">Year <input value={year} onChange={(event) => set("year", event.target.value)} placeholder="2026-27" /></label>
      </StatementHead>
      {mayKeep && (
        <section className="statement-section">
          <h2>Keep a Form 26AS</h2>
          <p className="muted">Download the year's Form 26AS from TRACES as text (or save it as CSV) and keep it here. A later one of the year carries the matches; nothing is filed. <Link to="/accounts/deductor-tans">The TAN register</Link> says which customer each deductor is.</p>
          <div className="field-grid">
            <Field label="The file" hint={fileName ? `${fileName} is loaded` : "TRACES' text download, or CSV"}>
              {(id) => <input id={id} type="file" accept=".txt,.csv,text/plain,text/csv" onChange={(event) => read(event.target.files?.[0])} />}
            </Field>
          </div>
          <ActionButton primary pending={act.pending} disabled={!text} onClick={() => void send()}>Keep this 26AS</ActionButton>
        </section>
      )}
      {report.isError ? <ErrorPanel error={report.error} retry={() => void report.refetch()} /> : !data ? <p className="muted">Reading…</p> : (
        <>
          <section className="statement-section">
            <h2>{data.statement ? `Form 26AS ${data.financial_year} made on ${date(data.statement.made_on)}` : `No Form 26AS of ${data.financial_year} is kept`}</h2>
            {data.statement && (
              <p className="muted">PAN {data.statement.pan}, {data.statement.assessee}; kept {dateTime(data.statement.kept_on)}{data.statement.kept_by ? ` by ${data.statement.kept_by}` : ""}.
                {data.statements.length > 1 && ` Superseded: ${data.statements.filter((row) => !row.current).map((row) => `made on ${date(row.made_on)}`).join(", ")}.`}</p>
            )}
            {data.statement && mayMatch && (
              <ActionButton pending={again.pending}
                onClick={() => void again.run("POST", `${STATEMENTS}${data.statement!.id}/match/`, {}, { done: (made) => `${count(made.matched)} more matched` })}>
                Match again
              </ActionButton>
            )}
          </section>
          <div className="tiles">
            <div className="tile"><span>Credited in 26AS</span><strong data-total="credited">{money(data.totals.credited)}</strong><small>Booked F or P</small></div>
            <div className="tile"><span>Matched</span><strong data-total="matched">{money(data.totals.matched)}</strong><small>Each to one deduction</small></div>
            <div className={`tile${aboveZero(data.totals.not_in_26as) ? " bad" : ""}`}>
              <span>In the books, not in 26AS</span><strong data-total="not_in_26as">{money(data.totals.not_in_26as)}</strong><small>Chase the customer</small>
            </div>
            <div className="tile"><span>In 26AS, not in the books</span><strong data-total="not_in_books">{money(data.totals.not_in_books)}</strong><small>Record it, or name the TAN</small></div>
            <div className="tile"><span>Not credited</span><strong data-total="not_credited">{money(data.totals.not_credited)}</strong><small>Booked U or O</small></div>
          </div>
          <section className="statement-section">
            <h2>Matched</h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th scope="col">Line</th><th scope="col">Deductor</th><th scope="col">TAN</th><th scope="col">Section</th><th scope="col">Date</th><th scope="col" className="k-money">Deducted</th><th scope="col">Customer</th><th scope="col">Invoice</th><th scope="col">Matched</th><th scope="col"><span className="visually-hidden">Undo</span></th></tr></thead>
                <tbody>
                  {data.matched.map((row) => (
                    <tr key={row.match}>
                      <td>{row.entry.line}</td><td>{row.entry.deductor}</td><td>{row.entry.tan}</td><td>{row.entry.section}</td><td>{date(row.entry.transaction_date)}</td>
                      <td className="k-money">{money(row.entry.deducted)}</td><td>{row.deduction.customer_name}</td>
                      <td><Link to={`/accounts/customer-tds/${row.deduction.id}`}>{row.deduction.invoice_number}</Link></td>
                      <td>{date(row.matched_on)}{row.by_hand ? " by hand" : ""}</td>
                      <td>{mayUndo && <Undo match={row.match} line={row.entry.line} />}</td>
                    </tr>
                  ))}
                  {data.matched.length === 0 && <tr><td colSpan={10} className="muted">Nothing matched.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
          <section className="statement-section">
            <h2>In Form 26AS, not matched</h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th scope="col">Line</th><th scope="col">Deductor</th><th scope="col">TAN</th><th scope="col">Section</th><th scope="col">Date</th><th scope="col">Status</th><th scope="col" className="k-money">Deducted</th><th scope="col">Why</th><th scope="col"><span className="visually-hidden">Match</span></th></tr></thead>
                <tbody>
                  {data.entries_unmatched.map((row) => (
                    <tr key={row.entry.id}>
                      <td>{row.entry.line}</td><td>{row.entry.deductor}</td><td>{row.entry.tan}</td><td>{row.entry.section}</td><td>{date(row.entry.transaction_date)}</td>
                      <td>{row.entry.status} {row.entry.status_label}</td><td className="k-money">{money(row.entry.deducted)}</td><td>{row.why}</td>
                      <td>{mayMatch && <HandMatch entry={row.entry} books={data.books_unmatched.map((book) => book.deduction)} />}</td>
                    </tr>
                  ))}
                  {data.entries_unmatched.length === 0 && <tr><td colSpan={9} className="muted">Every entry is matched.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
          <section className="statement-section">
            <h2>In the books, not in Form 26AS</h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th scope="col">Date</th><th scope="col">Customer</th><th scope="col">Invoice</th><th scope="col">Section</th><th scope="col" className="k-money">Deducted</th><th scope="col">Why</th></tr></thead>
                <tbody>
                  {data.books_unmatched.map((row) => (
                    <tr key={row.deduction.id}>
                      <td>{date(row.deduction.date)}</td><td>{row.deduction.customer_name}</td>
                      <td><Link to={`/accounts/customer-tds/${row.deduction.id}`}>{row.deduction.invoice_number}</Link></td>
                      <td>{row.deduction.section}</td><td className="k-money">{money(row.deduction.amount)}</td><td>{row.why}</td>
                    </tr>
                  ))}
                  {data.books_unmatched.length === 0 && <tr><td colSpan={6} className="muted">Every deduction of the year is in Form 26AS.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
          <section className="statement-section">
            <h2>Matches undone</h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th scope="col">Undone</th><th scope="col">Line</th><th scope="col">Deductor</th><th scope="col" className="k-money">Deducted</th><th scope="col">Deduction</th><th scope="col">Why</th></tr></thead>
                <tbody>
                  {data.undone.map((row) => (
                    <tr key={row.match}>
                      <td>{date(row.undone_on)}</td><td>{row.entry.line}</td><td>{row.entry.deductor}</td><td className="k-money">{money(row.entry.deducted)}</td>
                      <td>{row.deduction.customer_name} · {row.deduction.invoice_number}</td><td>{row.reason}</td>
                    </tr>
                  ))}
                  {data.undone.length === 0 && <tr><td colSpan={6} className="muted">No match undone.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </section>
  );
}
