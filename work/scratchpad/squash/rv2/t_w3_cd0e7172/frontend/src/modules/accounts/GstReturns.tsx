import { Link } from "react-router";

import { useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { today } from "../../forms/fields";
import { count, date, money } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { StatementHead, usePeriod } from "./Statement";

type Heads = { igst: string; cgst: string; sgst: string; cess: string; taxable?: string };

interface Gstr1 {
  gstin: string;
  warnings: string[];
  not_built: string[];
  [section: string]: unknown;
}

/** A purchase document whose credit this return does not claim: held (and why), or lapsed. */
interface HeldRow {
  bill: number; number: string; reference: string; vendor: string; date: string;
  igst: string; cgst: string; sgst: string; cess: string; reason: string;
}

/** What the month's standing set-off paid (apps/gst/setoff.py): from credit, and by its challan. */
interface SetOffPaid {
  id: number; date: string; cpin: string;
  paid_through_itc: Heads; paid_in_cash: Heads; interest: Heads; late_fee: Heads;
}

interface Gstr3b {
  gstin: string;
  "3.1a": Heads; "3.1b": Heads; "3.1c": Heads; "3.1d": Heads; "3.1e": Heads;
  "4A1": Heads; "4A3": Heads; "4A5": Heads; "4B1": Heads; "4B2": Heads; "4C": Heads; "4D1": Heads; "4D2": Heads;
  "5": { inter: string; intra: string };
  itc_held: HeldRow[];
  itc_lapsed?: HeldRow[];
  // The working behind table 6.1: what credit may set off, and what must be paid in cash (reverse charge).
  "6.1_working"?: Record<Working, Heads> & { ledger: { to_pay: string; ledger: string; agrees: boolean }; set_off?: SetOffPaid | null };
  not_built?: string[];
  warnings: string[];
}

type Working = "payable" | "credit_may_set_off" | "brought" | "carried" | "taken_back" | "credit_of_the_period" | "cash_only" | "paid_in_cash" | "still_to_pay_in_cash";

const ROWS_6: [Working, string][] = [
  ["payable", "Tax payable"],
  ["credit_may_set_off", "of it, other than reverse charge: credit may pay it"],
  ["taken_back", "of that, 4(C) below nil: credit taken back beyond the month's, payable as tax"],
  // 3.1 below nil under a head, as the set-off works it (setoff.carry): it once showed tax payable below nil.
  ["brought", "Output below nil, brought from the month before's set-off, taken off it"],
  ["carried", "Output below nil, carried to the months after"],
  ["cash_only", "of it, reverse charge: paid in cash only"],
  ["paid_in_cash", "Reverse charge paid in cash by challan"],
  ["still_to_pay_in_cash", "Reverse charge still to pay in cash"],
  ["credit_of_the_period", "Net ITC of the month, 4(C)"],
];

const SET_OFF_ROWS: [keyof SetOffPaid & ("paid_through_itc" | "paid_in_cash" | "interest" | "late_fee"), string][] = [
  ["paid_through_itc", "Paid through ITC"], ["paid_in_cash", "Tax paid in cash"],
  ["interest", "Interest, s.50"], ["late_fee", "Late fee, s.47"],
];

const SECTIONS: [string, string][] = [
  ["b2b", "B2B invoices"], ["b2cl", "B2C large"], ["b2cs", "B2C small"], ["exp", "Exports"],
  ["cdnr", "Credit/debit notes (registered)"], ["cdnur", "Credit/debit notes (unregistered)"],
  ["hsn_b2b", "HSN summary, B2B"], ["hsn_b2c", "HSN summary, B2C"], ["documents", "Documents issued"],
  ["advances_received", "11A Advances received, not yet invoiced"], ["advances_adjusted", "11B Advances adjusted"],
];

/** Table 3.1, with the taxable value. */
const ROWS_31: [keyof Gstr3b, string][] = [
  ["3.1a", "3.1(a) Outward taxable"], ["3.1b", "3.1(b) Zero rated"], ["3.1c", "3.1(c) Nil and exempt"],
  ["3.1d", "3.1(d) Inward, reverse charge"], ["3.1e", "3.1(e) Non-GST"],
];

/**
 * Table 4, every row the portal asks for, in its order. A row the books do not compile says so, with the reason
 * the API gives in not_built (its text starts with the row, "4(A)(2): ..."); it is never shown as nil.
 */
const ROWS_4: [string, string, string?][] = [
  ["4A1", "4(A)(1) Import of goods"],
  ["4A2", "4(A)(2) Import of services", "4(A)(2)"],
  ["4A3", "4(A)(3) Inward supplies liable to reverse charge"],
  ["4A4", "4(A)(4) Inward supplies from an ISD", "4(A)(4)"],
  ["4A5", "4(A)(5) All other ITC"],
  ["4B1", "4(B)(1) Reversed: rules 38, 42, 43 and s.17(5)"],
  ["4B2", "4(B)(2) Reversed: others"],
  ["4C", "4(C) Net ITC available, (A) − (B)"],
  ["4D1", "4(D)(1) Reclaimed, reversed in 4(B)(2) of an earlier month"],
  ["4D2", "4(D)(2) Ineligible: s.16(4) and place of supply"],
];

const HEAD_CELLS = (heads: Heads | undefined) => (
  <>
    <td className="k-money">{money(heads?.igst)}</td><td className="k-money">{money(heads?.cgst)}</td>
    <td className="k-money">{money(heads?.sgst)}</td><td className="k-money">{money(heads?.cess)}</td>
  </>
);

/** The documents whose credit the month does not claim, with the reason each waits or is lost. */
function HeldList({ title, rows }: { title: string; rows: HeldRow[] }) {
  const { can } = useAccess();
  if (rows.length === 0) return null;
  return (
    <>
      <h3>{title}</h3>
      <table aria-label={title}>
        <thead><tr>
          <th scope="col">Bill</th><th scope="col">Supplier</th><th scope="col">Date</th>
          <th scope="col" className="k-money">IGST</th><th scope="col" className="k-money">CGST</th>
          <th scope="col" className="k-money">SGST</th><th scope="col" className="k-money">Cess</th><th scope="col">Why</th>
        </tr></thead>
        <tbody>
          {rows.map((row) => (
            <tr key={`${row.bill}-${row.number}`}>
              <td>{can("purchasing.view_bill") ? <Link to={`/purchasing/bills/${row.bill}`}>{row.number}</Link> : row.number}{row.reference ? ` · ${row.reference}` : ""}</td>
              <td>{row.vendor}</td><td>{date(row.date)}</td>
              {HEAD_CELLS(row)}
              <td>{row.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/**
 * The month's returns as the books make them: compiled from what was
 * posted, nothing stored and nothing filed. GSTR-1 downloads in the
 * offline tool's shape, to validate there before uploading.
 */
export default function GstReturns() {
  const { values, set } = usePeriod(["period"], { period: today().slice(0, 7) });
  const period = values.period!;
  const one = useGet<Gstr1>("/api/gst/gstr1/", { period });
  const three = useGet<Gstr3b>("/api/gst/gstr3b/", { period });
  const { can } = useAccess();
  const warnings = [...new Set([...(one.data?.warnings ?? []), ...(three.data?.warnings ?? [])])];
  return (
    <section className="report statement">
      <StatementHead title="GST returns">
        <label className="inline">Month <input type="month" value={period} onChange={(e) => set("period", e.target.value)} /></label>
        <a className="btn" href={`/api/gst/gstr1/json/?period=${period}`} download={`GSTR1-${period}.json`}>GSTR-1 JSON</a>
      </StatementHead>
      {warnings.length > 0 && (
        <div className="note warn" role="note">
          <strong>Look at these before filing.</strong>
          <ul>{warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
        </div>
      )}
      {one.isError ? <ErrorPanel error={one.error} retry={() => void one.refetch()} /> : (
        <section className="statement-section">
          <h2>GSTR-1 · {one.data?.gstin || "no GSTIN set"}</h2>
          <table>
            <tbody>
              {SECTIONS.map(([key, label]) => (
                <tr key={key}><td>{label}</td><td className="k-quantity">{one.data ? count(((one.data[key] as unknown[]) ?? []).length) : "…"}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {three.isError ? <ErrorPanel error={three.error} retry={() => void three.refetch()} /> : (
        <section className="statement-section">
          <h2>GSTR-3B</h2>
          <table aria-label="GSTR-3B tables 3.1 and 5">
            <thead><tr><th scope="col" /><th scope="col" className="k-money">Taxable</th><th scope="col" className="k-money">IGST</th><th scope="col" className="k-money">CGST</th><th scope="col" className="k-money">SGST</th><th scope="col" className="k-money">Cess</th></tr></thead>
            <tbody>
              {ROWS_31.map(([key, label]) => {
                const heads = three.data?.[key] as Heads | undefined;
                return (
                  <tr key={String(key)}>
                    <td>{label}</td>
                    <td className="k-money">{heads?.taxable !== undefined ? money(heads.taxable) : ""}</td>
                    {HEAD_CELLS(heads)}
                  </tr>
                );
              })}
              <tr><td>5 Exempt, nil and non-GST inward</td><td className="k-money" colSpan={5}>
                {three.data ? `${money(three.data["5"].inter)} inter-state · ${money(three.data["5"].intra)} within the state` : "…"}</td></tr>
            </tbody>
          </table>
          <h3>4 Eligible ITC</h3>
          <table aria-label="GSTR-3B table 4, eligible ITC">
            <thead><tr><th scope="col" /><th scope="col" className="k-money">IGST</th><th scope="col" className="k-money">CGST</th><th scope="col" className="k-money">SGST</th><th scope="col" className="k-money">Cess</th></tr></thead>
            <tbody>
              {ROWS_4.map(([key, label, unbuilt]) => {
                if (unbuilt) {
                  const why = three.data?.not_built?.find((line) => line.startsWith(unbuilt));
                  return <tr key={key}><td>{label}</td><td colSpan={4}>Not compiled here{why ? `: ${why.slice(unbuilt.length + 1).trim()}` : ""}. Work it from the documents.</td></tr>;
                }
                return <tr key={key}><td>{label}</td>{HEAD_CELLS(three.data?.[key as keyof Gstr3b] as Heads | undefined)}</tr>;
              })}
            </tbody>
          </table>
          <HeldList title="Credit held, not claimed this month" rows={three.data?.itc_held ?? []} />
          <HeldList title="Credit lost, s.16(4)" rows={three.data?.itc_lapsed ?? []} />
          {three.data?.["6.1_working"] && (
            <>
              <h3>6.1 Payment of tax: the working</h3>
              <table aria-label="6.1 Payment of tax">
                <thead><tr><th scope="col" /><th scope="col" className="k-money">IGST</th><th scope="col" className="k-money">CGST</th><th scope="col" className="k-money">SGST</th><th scope="col" className="k-money">Cess</th></tr></thead>
                <tbody>
                  {ROWS_6.map(([key, label]) => (
                    <tr key={key}><td>{label}</td>{HEAD_CELLS(three.data["6.1_working"]![key])}</tr>
                  ))}
                </tbody>
              </table>
              {three.data["6.1_working"].set_off ? (
                <table aria-label="6.1 Paid by the set-off">
                  <caption>
                    Paid by {can("gst.view_gstsetoff")
                      ? <Link to={`/accounts/gst-set-offs/${three.data["6.1_working"].set_off.id}`}>the set-off of {date(three.data["6.1_working"].set_off.date)}</Link>
                      : `the set-off of ${date(three.data["6.1_working"].set_off.date)}`}
                    {three.data["6.1_working"].set_off.cpin ? `, challan CPIN ${three.data["6.1_working"].set_off.cpin}` : ", from credit alone"}
                  </caption>
                  <thead><tr><th scope="col" /><th scope="col" className="k-money">IGST</th><th scope="col" className="k-money">CGST</th><th scope="col" className="k-money">SGST</th><th scope="col" className="k-money">Cess</th></tr></thead>
                  <tbody>
                    {SET_OFF_ROWS.map(([key, label]) => (
                      <tr key={key}><td>{label}</td>{HEAD_CELLS(three.data["6.1_working"]!.set_off![key])}</tr>
                    ))}
                  </tbody>
                </table>
              ) : three.data["6.1_working"].set_off === null ? (
                <p className="note" role="note">No set-off stands for the month: the tax other than reverse charge is not paid in these books yet.</p>
              ) : null /* figures kept by a filing recorded before the set-off was read here */}
              <p className={three.data["6.1_working"].ledger.agrees ? "note" : "form-error"} role="note">
                Reverse charge is paid in cash, never from credit (CGST Act s.49(4), s.2(82)). Still to pay by the bills and
                challans, all months: {money(three.data["6.1_working"].ledger.to_pay)}; in the ledger accounts it is owed
                into: {money(three.data["6.1_working"].ledger.ledger)}. How much of the rest credit pays is the month's set-off,
                worked in the order of s.49(5), s.49A and Rule 88A from the credit ledger the last set-off left.
              </p>
            </>
          )}
        </section>
      )}
    </section>
  );
}
