import { Link } from "react-router";

import { withQuery, type Query } from "../../api/client";
import { money } from "../../lib/format";

/** The figures of one line of an annual statement: this year beside the year before. Exact strings. */
export interface Pair { current: string; previous: string }
export interface AccountLine extends Pair { account_id: number | null; code: string; name: string }
export interface Heading extends Pair { key: string; label: string; accounts: AccountLine[] }
export interface Inferred { account_id: number; code: string; name: string; heading: string; heading_label: string }

/** A link that downloads the statement the screen shows as an Excel workbook, from the same address. */
export function Download({ path, query, name }: { path: string; query: Query; name: string }) {
  return <a className="btn" href={withQuery(path, { ...query, download: "xlsx" })} download={name}>Excel</a>;
}

export function PairCells({ pair, strong = false }: { pair: Pair; strong?: boolean }) {
  return strong ? (
    <><td className="k-money"><strong>{money(pair.current)}</strong></td><td className="k-money"><strong>{money(pair.previous)}</strong></td></>
  ) : (
    <><td className="k-money">{money(pair.current)}</td><td className="k-money">{money(pair.previous)}</td></>
  );
}

/** A heading and, under it, the accounts it is made of, each opening on its ledger. */
export function HeadingRows({ heading, ledger, showLabel = true }: { heading: Heading; ledger: string; showLabel?: boolean }) {
  return (
    <>
      {showLabel && <tr><td className="indent-1">{heading.label}</td><td /><PairCells pair={heading} /></tr>}
      {heading.accounts.map((line) => (
        <tr key={`${heading.key}-${line.account_id ?? line.name}`} className="muted">
          <td className="indent-2">{line.name}</td>
          <td className="code">{line.account_id ? <Link to={`/accounts/chart/${line.account_id}${ledger}`}>{line.code}</Link> : ""}</td>
          <PairCells pair={line} />
        </tr>
      ))}
    </>
  );
}

export function TwoYearHead({ current, previous }: { current: string; previous: string }) {
  return (
    <thead>
      <tr><th scope="col">Particulars</th><th scope="col">Account</th>
        <th scope="col" className="k-money">{current}</th><th scope="col" className="k-money">{previous}</th></tr>
    </thead>
  );
}

/** Accounts reported under a heading worked out rather than given: the accountant's to confirm before signing. */
export function InferredList({ rows }: { rows: Inferred[] }) {
  if (rows.length === 0) return null;
  return (
    <section className="statement-section">
      <h2>Headings worked out, not given</h2>
      <p className="muted">Give each its Schedule III heading on the account before the accounts are signed.</p>
      <ul>
        {rows.map((row) => (
          <li key={row.account_id}><Link to={`/accounts/chart/${row.account_id}/edit`}>{row.code} {row.name}</Link>: {row.heading_label}</li>
        ))}
      </ul>
    </section>
  );
}
