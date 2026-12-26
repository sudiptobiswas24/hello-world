import { today } from "../../forms/fields";
import { date } from "../../lib/format";
import { ReportView } from "../../views/ReportView";
import { endedYears } from "./annual";

type Row = Record<string, unknown>;
type Annual = { rows: Row[]; warnings: string[]; not_kept: string[]; cut_off: string; year: string;
  filed?: { filed_on: string; arn: string } };

/** What the screen says above the tables: as filed or compiled, the cut-off, what to look at, what is not kept. */
function Above({ data }: { data: Annual }) {
  return (
    <>
      <p>
        {data.filed ? `Filed on ${date(data.filed.filed_on)}${data.filed.arn ? `, ARN ${data.filed.arn}` : ""}: its figures as kept then.`
          : `Compiled from the year's GSTR-1 and GSTR-3B; the next year's returns are read to ${date(data.cut_off)}.`}{" "}
        <a className="btn" href={`/api/gst/annual/return/json/?year=${data.year}`} download={`GSTR9-${data.year}.json`}>GSTR-9 JSON</a>
      </p>
      {data.warnings.length > 0 && (
        <div className="note warn" role="note">
          <strong>Look at these before filing.</strong>
          <ul>{data.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
        </div>
      )}
      <details>
        <summary>Not kept in these books ({data.not_kept.length})</summary>
        <ul>{data.not_kept.map((line) => <li key={line}>{line}</li>)}</ul>
      </details>
    </>
  );
}

/**
 * GSTR-9 for a financial year, table by table: tables 4 and 5 from the year's GSTR-1, 6 to 9 from its GSTR-3B, Part V
 * from the next year's returns to 30 November, each of those rows flagged. The JSON is the portal's, to check in the
 * offline tool before uploading; nothing is filed from here.
 */
export default function Gstr9() {
  const years = endedYears(today());
  return (
    <ReportView<Annual, Row>
      title="GSTR-9 annual return"
      endpoint="/api/gst/annual/return/"
      params={[{ key: "year", label: "Year", kind: "choice", choices: years, initial: years[0]?.[0], required: true }]}
      rows={(data) => data.rows}
      above={(data) => <Above data={data} />}
      columns={[
        { key: "table", label: "Table", width: "7rem" },
        { key: "part", label: "Part" },
        { key: "description", label: "Description" },
        { key: "taxable", label: "Value", kind: "money", width: "9rem" },
        { key: "igst", label: "IGST", kind: "money", width: "8rem" },
        { key: "cgst", label: "CGST", kind: "money", width: "8rem" },
        { key: "sgst", label: "SGST", kind: "money", width: "8rem" },
        { key: "cess", label: "Cess", kind: "money", width: "7rem" },
        { key: "next_year", label: "Next year's", width: "7rem", render: (row) => (row.next_year ? "Next year's" : "") },
      ]}
      empty="Nothing to show for this year."
    />
  );
}
