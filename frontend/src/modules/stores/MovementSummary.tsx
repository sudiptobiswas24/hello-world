import { quantity } from "../../lib/format";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { type: string; label: string; in: string; out: string; count: number; [key: string]: unknown }
interface Data { start: string; end: string; rows: Row[] }

const PARAMS: ParamDef[] = [
  { key: "start", label: "From", kind: "date", initial: "month-start", required: true },
  { key: "end", label: "To", kind: "date", initial: "today", required: true },
];

/** What moved in a window, by kind of movement: did nothing happen, or did a great deal happen twice. */
export default function MovementSummary() {
  return (
    <ReportView<Data, Row>
      title="Movement summary"
      endpoint="/api/inventory/stock-reports/movements/"
      params={PARAMS}
      rows={(data) => data.rows.map((row) => ({ ...row, id: row.type }))}
      columns={[
        { key: "label", label: "Kind" },
        { key: "count", label: "Movements", width: "8rem", render: (row) => String(row.count) },
        { key: "in", label: "In", kind: "quantity", render: (row) => quantity(row.in) },
        { key: "out", label: "Out", kind: "quantity", render: (row) => quantity(row.out) },
      ]}
      empty="Nothing moved in that window."
    />
  );
}
