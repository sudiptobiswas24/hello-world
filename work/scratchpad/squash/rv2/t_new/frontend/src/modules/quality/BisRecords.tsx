import { withQuery } from "../../api/client";
import { count, date } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };
interface Check { characteristic: string; state: string; number?: string; inspected_on?: string; since_voided?: boolean }
interface Test { inspection: number; number: string; inspected_on: string; lot: string; sku: string; characteristic: string; passed: boolean; voided: boolean }
interface Records { licence_id: number; start: string; end: string; licence: string; standard: string; markings: Row[]; tests: Test[]; bags_marked: number; months: { month: string; bags: number }[] }

const tested = (row: Row) => ((row.checks as Check[]) ?? []).map((check) =>
  `${check.characteristic} ${check.state}${check.number ? ` (${check.number})` : ""}${check.since_voided ? ", inspection since voided" : ""}`).join("; ");

/**
 * What a BIS inspection reads (L29): the marking register for a licence and a window, what each lot was tested on
 * before it was marked, every test of a licensed product in the window, and the bags marked a month for the
 * marking fee. The same records download as an Excel workbook.
 */
export default function BisRecords() {
  const columns: Column<Row>[] = [
    { key: "marked_on", label: "Marked on", width: "9rem", render: (row) => date(row.marked_on as string) },
    { key: "lot", label: "Lot", width: "8rem" },
    { key: "sku", label: "Product", width: "9rem" },
    { key: "bags", label: "Bags", kind: "quantity", width: "8rem", render: (row) => count(row.bags as number) },
    { key: "checks", label: "Tested", render: tested },
    { key: "voided", label: "", width: "14rem", render: (row) => (row.voided ? `Voided: ${String(row.voided_reason)}` : "") },
  ];
  return (
    <ReportView<Records, Row>
      title="BIS inspection records"
      endpoint={(values) => (values.licence ? `/api/quality/bis-licences/${values.licence}/records/` : null)}
      params={[
        { key: "licence", label: "Licence", kind: "ref", required: true,
          ref: { endpoint: "/api/quality/bis-licences/", permission: "quality.view_bislicence",
            label: (row) => String(row.number), value: (row) => String(row.id) } },
        { key: "start", label: "From", kind: "date", initial: "month-start", required: true },
        { key: "end", label: "To", kind: "date", initial: "today", required: true },
      ]}
      send={(values) => ({ start: values.start!, end: values.end! })}
      rows={(data) => data.markings}
      columns={columns}
      waiting="Choose a licence."
      empty="Nothing was marked under this licence in these days."
      above={(data) => (
        <section className="report-above" aria-label="Summary">
          <p>
            {data.licence} · {data.standard}: <strong>{count(data.bags_marked)}</strong> bags marked
            {data.months.length > 0 && ` (${data.months.map((m) => `${m.month}: ${count(m.bags)}`).join(", ")})`}.{" "}
            <a className="btn" download href={withQuery(`/api/quality/bis-licences/${data.licence_id}/records/`,
              { start: data.start, end: data.end, download: "xlsx" })}>Excel</a>
          </p>
          <table aria-label="Tests in the window">
            <thead><tr><th scope="col">Inspected on</th><th scope="col">Inspection</th><th scope="col">Lot</th><th scope="col">Test</th><th scope="col">Result</th></tr></thead>
            <tbody>
              {data.tests.map((test) => (
                <tr key={`${test.inspection}-${test.characteristic}`}>
                  <td>{date(test.inspected_on)}</td><td>{test.number}</td><td>{test.lot}</td><td>{test.characteristic}</td>
                  <td>{test.passed ? "Pass" : "Fail"}{test.voided ? " (voided)" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    />
  );
}
