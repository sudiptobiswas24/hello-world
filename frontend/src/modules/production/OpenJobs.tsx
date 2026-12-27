import { Link } from "react-router";

import { aboveZero } from "../../lib/decimal";
import { date, quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };
type Step = { sequence: number; name: string; completed: string };

/**
 * The WIP and sales-order job view (job_view.py): for each confirmed order with something still owed, each line's
 * runs, the stage each reached, what came off each step and when it is expected to finish. A line nothing is making
 * says so.
 */
export default function OpenJobs() {
  const columns: Column<Row>[] = [
    { key: "order", label: "Order", width: "8rem" },
    { key: "customer", label: "Customer", width: "12rem" },
    { key: "item", label: "Item", width: "8rem" },
    { key: "promised", label: "Promised", width: "8rem", render: (row) => date(row.promised as string) },
    { key: "line_ordered", label: "Ordered", kind: "quantity", width: "8rem",
      render: (row) => `${quantity(row.line_ordered as string)} ${String(row.uom)}` },
    { key: "run", label: "Run", width: "8rem",
      render: (row) => (row.run_id ? <Link to={`/production/work-orders/${String(row.run_id)}`}>{String(row.run)}</Link> : "—") },
    { key: "run_ordered", label: "On the run", kind: "quantity", width: "8rem",
      render: (row) => (row.run_ordered == null ? "" : quantity(row.run_ordered as string)) },
    { key: "stage", label: "Stage reached", width: "10rem" },
    { key: "at_each_stage", label: "Off each step",
      render: (row) => ((row.steps as Step[] | undefined) ?? [])
        .map((step) => `${step.sequence} ${step.name} ${quantity(step.completed)}`).join(" · ") },
    { key: "expected", label: "Expected", width: "9rem",
      // Late is also a promised day gone with nothing scheduled, or nothing on a run: then there is no finish to show.
      render: (row) => (row.late
        ? <span className="pill pill-warn">{row.expected ? `${date(row.expected as string)} · late` : "Late"}</span>
        : row.expected ? date(row.expected as string) : (row.run_id ? "Not scheduled" : "")) },
    { key: "uncovered", label: "Not on a run", kind: "quantity", width: "8rem",
      render: (row) => (aboveZero(row.uncovered as string) ? quantity(row.uncovered as string) : "") },
  ];
  return (
    <ReportView<Row[], Row>
      title="Open orders in production"
      endpoint="/api/manufacturing/work-orders/open-jobs/"
      params={[]}
      rows={(data) => data.map((row, index) => ({ ...row, id: index + 1 }))}
      columns={columns}
      empty="No confirmed order owes anything."
    />
  );
}
