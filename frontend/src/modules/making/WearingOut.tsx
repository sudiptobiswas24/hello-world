import { Link } from "react-router";

import { date, quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };
interface Answer { tool: Record<string, unknown> & { id: number }; used_percent: string; remaining: string }

/**
 * Tools past a share of their present engraving's life, worst first (tooling.wearing_out): the list that stops a
 * cylinder running out mid-order. A re-engraved cylinder counts from its re-engraving (O724).
 */
export default function WearingOut() {
  const columns: Column<Row>[] = [
    { key: "code", label: "Tool", width: "10rem", render: (row) => <Link to={`/making/tools/${row.id}`}>{String(row.code)}</Link> },
    { key: "name", label: "Name" },
    { key: "life_since", label: "Life counted from", width: "11rem",
      render: (row) => (row.life_since ? date(String(row.life_since)) : "Its first engraving") },
    { key: "used_percent", label: "Used", kind: "quantity", width: "7rem", render: (row) => `${quantity(row.used_percent as string, 2)}%` },
    { key: "remaining", label: "Left", kind: "quantity", width: "9rem", render: (row) => quantity(row.remaining as string, 0) },
  ];
  return (
    <ReportView<Answer[], Row>
      title="Tools wearing out"
      endpoint="/api/manufacturing/tools/wearing_out/"
      params={[{ key: "threshold", label: "Past", kind: "choice", required: true, initial: "90",
        choices: [["90", "90% of its life"], ["75", "75% of its life"], ["50", "50% of its life"], ["0", "Any use"]] }]}
      rows={(data) => data.map((row) => ({ ...row.tool, id: row.tool.id, used_percent: row.used_percent, remaining: row.remaining }))}
      columns={columns}
      empty="No tool is past that share of its life."
    />
  );
}
