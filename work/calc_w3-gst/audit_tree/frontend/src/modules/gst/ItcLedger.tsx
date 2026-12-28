import { useAct, useGet } from "../../api/hooks";
import { money } from "../../lib/format";
import { ReportView } from "../../views/ReportView";
import { useAccess } from "../../auth/me";

type Claim = {
  bill: number; number: string; reference: string; vendor: string; date: string; table: string; filed_on: string;
  igst: string; cgst: string; sgst: string; cess: string;
};
type Row = Claim & { id: string; period: string };
type Due = {
  bill: number | null; delivery: number | null; number: string; kind: string; reason: string;
  igst: string; cgst: string; sgst: string; cess: string;
};

const KIND: Record<string, string> = {
  rule37: "Rule 37 reversal", rule37_reclaim: "Rule 37 reclaim", s17_5: "17(5) blocked", s17_5_reclaim: "17(5) given back",
  s16_4: "16(4) lapsed", s16_4_reclaim: "16(4) given back",
  s16_4b: "16(4) lapsed, 17(5) blocked", s16_4b_reclaim: "16(4) blocked given back",
  s17_5r: "17(5) blocked, reverse charge", s17_5r_reclaim: "17(5) reverse charge given back",
  s17_5h: "17(5)(h) free sample", s17_5h_reclaim: "17(5)(h) sample came back",
};

/**
 * What a review today would take back or give back (Rule 37, s.17(5), s.16(4), free samples under s.17(5)(h)), and
 * the button that books it.
 * Shown only to whoever may run the review; the server checks again.
 */
function CreditReview() {
  const { can } = useAccess();
  const allowed = can("gst.add_creditreversal");
  const due = useGet<Due[]>("/api/gst/credit-reversals/due/", undefined, allowed);
  const act = useAct<unknown[]>();
  if (!allowed) return null;
  const rows = due.data ?? [];
  return (
    <div className="panel">
      <h2>Credit review</h2>
      {rows.length === 0 ? <p>Nothing to take back or give back today.</p> : (
        <>
          <table className="table">
            <thead><tr><th>Bill or delivery</th><th>What</th><th>Why</th><th>IGST</th><th>CGST</th><th>SGST</th><th>Cess</th></tr></thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={`${row.bill ?? ""}-${row.delivery ?? ""}-${row.kind}-${index}`}>
                  <td>{row.number}</td><td>{KIND[row.kind] ?? row.kind}</td><td>{row.reason}</td>
                  <td className="num">{money(row.igst)}</td><td className="num">{money(row.cgst)}</td>
                  <td className="num">{money(row.sgst)}</td><td className="num">{money(row.cess)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <button type="button" className="btn primary" disabled={act.pending}
            onClick={() => void act.run("POST", "/api/gst/credit-reversals/review/", {},
              { done: (booked) => `Booked ${booked.length} reversal(s) and reclaim(s)` }).then(() => void due.refetch())}>
            Book the review
          </button>
        </>
      )}
    </div>
  );
}

/** The input-tax-credit ledger: each filed GSTR-3B's claims by month, and the review of what is taken back. */
export default function ItcLedger() {
  return (
    <ReportView<Record<string, Claim[]>, Row>
      title="Input credit ledger"
      endpoint="/api/gst/itc/"
      params={[
        { key: "from", label: "From", kind: "date", initial: "-365", required: true },
        { key: "to", label: "To", kind: "date", initial: "today", required: true },
      ]}
      send={(values) => ({ from: (values.from ?? "").slice(0, 7), to: (values.to ?? "").slice(0, 7) })}
      rows={(data) => Object.entries(data).flatMap(([period, claims]) => claims.map((claim) => ({
        ...claim, id: `${period}-${claim.bill}`, period,
      })))}
      above={() => <CreditReview />}
      columns={[
        { key: "period", label: "Claimed in", width: "7rem" },
        { key: "number", label: "Bill", width: "9rem" },
        { key: "reference", label: "Supplier's invoice", width: "10rem" },
        { key: "vendor", label: "Supplier" },
        { key: "date", label: "Dated", kind: "date", width: "7rem" },
        { key: "table", label: "Table", width: "5rem" },
        { key: "igst", label: "IGST", kind: "money", width: "8rem" },
        { key: "cgst", label: "CGST", kind: "money", width: "8rem" },
        { key: "sgst", label: "SGST", kind: "money", width: "8rem" },
        { key: "cess", label: "Cess", kind: "money", width: "7rem" },
      ]}
      empty="No filed GSTR-3B claimed credit in these months."
    />
  );
}
