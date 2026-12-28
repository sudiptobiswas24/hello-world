import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";
import { money } from "../../lib/format";
import { today } from "../../forms/fields";

interface Row {
  category: string; name: string; method: string; life_months: number | null; part_c: string; part_c_life_years: number | null;
  life_justification: string; life_changes: string[]; residual_percent: string | null; residual_justification: string;
  gross_opening: string; additions: string; disposals: string; gross_adjustments: string; gross_closing: string;
  depreciation_opening: string; depreciation_for_period: string; depreciation_on_disposals: string;
  depreciation_adjustments: string; depreciation_closing: string; net_opening: string; net_closing: string;
  [key: string]: unknown;
}
interface Schedule { start: string; end: string; rows: Row[]; totals: Record<string, string> }

/** The first of April the financial year now running started on. */
function yearStart(): string {
  const now = today();
  const year = Number(now.slice(0, 4)) - (now.slice(5, 7) < "04" ? 1 : 0);
  return `${year}-04-01`;
}

const PARAMS: ParamDef[] = [
  { key: "start", label: "From", kind: "date", initial: yearStart(), required: true },
  { key: "end", label: "To", kind: "date", initial: "today", required: true },
];

const FIGURES: [keyof Row & string, string][] = [
  ["gross_opening", "Gross, opening"], ["additions", "Additions"], ["disposals", "Disposals"],
  ["gross_adjustments", "Gross, adjustments"], ["gross_closing", "Gross, closing"],
  ["depreciation_opening", "Depreciation, opening"], ["depreciation_for_period", "For the period"],
  ["depreciation_on_disposals", "On disposals"], ["depreciation_adjustments", "Depreciation, adjustments"],
  ["depreciation_closing", "Depreciation, closing"], ["net_opening", "Net, opening"], ["net_closing", "Net, closing"],
];

/** What Schedule II asks the notes to say of each category: its method, life against Part C's, and residual. */
function Disclosure({ rows }: { rows: Row[] }) {
  if (rows.length === 0) return null;
  return (
    <section className="notes">
      <h2>Depreciation policy</h2>
      <ul>
        {rows.map((row) => (
          <li key={row.category}>
            <strong>{row.name}</strong>: {row.method}
            {row.life_months != null ? `, ${row.life_months} months` : ""}
            {row.part_c ? ` (Part C ${row.part_c}${row.part_c_life_years != null ? `, ${row.part_c_life_years} years` : ""})` : ""}
            {row.residual_percent != null ? `; residual ${row.residual_percent}% of cost` : ""}
            {row.life_justification ? `. Life differs from Part C: ${row.life_justification}` : ""}
            {row.residual_justification ? `. Residual above 5%: ${row.residual_justification}` : ""}
            {row.life_changes.length > 0 ? `. Changed in the period: ${row.life_changes.join("; ")}` : ""}
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The fixed-asset schedule for the notes to the accounts (Schedule III): for each category the gross block, the
 * accumulated depreciation and the net block, opening to closing, as the register and the charges posted say.
 */
export default function FixedAssetSchedule() {
  const columns: Column<Row>[] = [
    { key: "name", label: "Category" },
    ...FIGURES.map(([key, label]) => ({ key, label, kind: "money" as const, width: "8rem" })),
  ];
  return (
    <ReportView<Schedule, Row>
      title="Fixed asset schedule"
      endpoint="/api/assets/assets/schedule/"
      params={PARAMS}
      rows={(data) => data.rows}
      columns={columns}
      above={(data) => <Disclosure rows={data.rows} />}
      foot={(_rows, data) => ["Total", ...FIGURES.map(([key]) => money(data.totals[key] ?? "0"))]}
      empty="No asset stood on the books in the period."
      waiting="Choose the period."
    />
  );
}
