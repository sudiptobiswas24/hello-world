import { type ReactNode, useRef } from "react";
import { Link, useSearchParams } from "react-router";

import { money } from "../../lib/format";

export interface Row {
  account: string;
  account_id: number;
  name: string;
  balance: string;
  natural?: string;
  opening?: string;
  debit?: string;
  credit?: string;
}

/** The address after some of its keys change; an empty value takes the key off. */
export function withChanges(current: URLSearchParams, changes: Record<string, string>): URLSearchParams {
  const next = new URLSearchParams(current);
  for (const [key, value] of Object.entries(changes)) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return next;
}

/**
 * A date or a period kept in the address, so a statement can be sent on.
 *
 * `set` takes one key and its value, or several at once. React Router hands
 * a functional update the address as this render read it, so two writes in
 * one tick each started from the same address and the second undid the
 * first: the day book's From and To snapped back to today, because each
 * change also cleared the page. Every write here starts from the last one
 * this hook made, so two in a row both land.
 */
export function usePeriod(keys: string[], defaults: Record<string, string>) {
  const [params, setParams] = useSearchParams();
  const written = useRef<{ from: URLSearchParams; to: URLSearchParams } | null>(null);
  const values = Object.fromEntries(keys.map((key) => [key, params.get(key) ?? defaults[key] ?? ""]));
  const set = (key: string | Record<string, string>, value = "") => {
    // A write not yet rendered is the address to build on; once the address
    // has moved on from the one it was built from, it is the address again.
    const base = written.current && written.current.from === params ? written.current.to : params;
    const next = withChanges(base, typeof key === "string" ? { [key]: value } : key);
    written.current = { from: params, to: next };
    setParams(next, { replace: true });
  };
  return { values, set };
}

/** One section of a statement: accounts, each opening on its ledger, and a total. */
export function Section({ title, rows, total, query, natural = true }: {
  title: string; rows: Row[]; total?: string; query: string; natural?: boolean;
}) {
  return (
    <section className="statement-section">
      <h2>{title}</h2>
      <table>
        <tbody>
          {rows.map((row) => (
            <tr key={row.account}>
              <td className="code"><Link to={`/accounts/chart/${row.account_id}${query}`}>{row.account}</Link></td>
              <td>{row.name}</td>
              <td className="k-money">{money(natural ? row.natural ?? row.balance : row.balance)}</td>
            </tr>
          ))}
          {rows.length === 0 && <tr><td colSpan={3} className="muted">Nothing.</td></tr>}
        </tbody>
        {total !== undefined && (
          <tfoot><tr><th colSpan={2} scope="row">Total {title.toLowerCase()}</th><td className="k-money">{money(total)}</td></tr></tfoot>
        )}
      </table>
    </section>
  );
}

export function StatementHead({ title, children, verdict }: { title: string; children: ReactNode; verdict?: ReactNode }) {
  return (
    <header className="list-head">
      <h1>{title}</h1>
      {children}
      {verdict}
    </header>
  );
}
