import { quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row {
  id: number; number: string; kind_label: string; issued_on: string; eo_ends: string; due: string; what: string;
  days_to_due: number; obligation_value: string; discharged_value: string; value_left: string;
  quantity_left: string | null; eo_unit: string; first_block_short: string | null; [key: string]: unknown;
}

const PARAMS: ParamDef[] = [
  { key: "as_of", label: "As on", kind: "date", initial: "today" },
  { key: "within", label: "Ending within", kind: "choice", initial: "90",
    choices: [["30", "30 days"], ["90", "90 days"], ["180", "180 days"], ["365", "a year"]] },
];

/**
 * Export obligations near their end: each open licence still short whose obligation, or EPCG first block, ends
 * within the days chosen (or has ended), with what is left to export; the nearest first.
 */
export default function ExportObligations() {
  const columns: Column<Row>[] = [
    { key: "number", label: "Licence", width: "8rem" },
    { key: "kind_label", label: "Kind" },
    { key: "what", label: "Due", render: (row) => (row.what === "first block" ? "First block" : "Obligation") },
    { key: "due", label: "By", kind: "date", width: "8rem" },
    { key: "days_to_due", label: "Days", width: "5rem", render: (row) => String(row.days_to_due) },
    { key: "obligation_value", label: "Obligation", kind: "money", width: "9rem" },
    { key: "discharged_value", label: "Exported", kind: "money", width: "9rem" },
    { key: "value_left", label: "Left", kind: "money", width: "9rem" },
    { key: "quantity_left", label: "Quantity left",
      render: (row) => (row.quantity_left === null ? "" : `${quantity(row.quantity_left, 3)} ${row.eo_unit}`) },
    { key: "first_block_short", label: "First block short", kind: "money", width: "9rem" },
  ];
  return (
    <ReportView<Row[], Row>
      title="Export obligations near their end"
      endpoint="/api/purchasing/export-obligations/"
      params={PARAMS}
      rows={(data) => data}
      columns={columns}
      empty="No licence's obligation ends within these days."
    />
  );
}
