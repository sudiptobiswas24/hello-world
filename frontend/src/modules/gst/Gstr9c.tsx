import { today } from "../../forms/fields";
import { date } from "../../lib/format";
import { ReportView } from "../../views/ReportView";
import { endedYears } from "./annual";

type Row = Record<string, unknown>;
type Reconciliation = { rows: Row[]; warnings: string[]; filed?: { filed_on: string; arn: string } };

/**
 * GSTR-9C for a financial year: the books' turnover (revenue from operations in the annual accounts) set against the
 * annual return's, each difference listed by what caused it; then taxable turnover, tax by rate and input credit.
 */
export default function Gstr9c() {
  const years = endedYears(today());
  return (
    <ReportView<Reconciliation, Row>
      title="GSTR-9C reconciliation"
      endpoint="/api/gst/annual/reconciliation/"
      params={[{ key: "year", label: "Year", kind: "choice", choices: years, initial: years[0]?.[0], required: true }]}
      rows={(data) => data.rows}
      above={(data) => (
        <>
          {data.filed && <p>Filed on {date(data.filed.filed_on)}{data.filed.arn ? `, ARN ${data.filed.arn}` : ""}: its figures as kept then.</p>}
          {data.warnings.length > 0 && (
            <div className="note warn" role="note"><ul>{data.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul></div>
          )}
        </>
      )}
      columns={[
        { key: "table", label: "Table", width: "7rem" },
        { key: "description", label: "Description" },
        { key: "amount", label: "Amount", kind: "money", width: "10rem" },
        { key: "igst", label: "IGST", kind: "money", width: "8rem" },
        { key: "cgst", label: "CGST", kind: "money", width: "8rem" },
        { key: "sgst", label: "SGST", kind: "money", width: "8rem" },
        { key: "cess", label: "Cess", kind: "money", width: "7rem" },
      ]}
      empty="Nothing to show for this year."
    />
  );
}
