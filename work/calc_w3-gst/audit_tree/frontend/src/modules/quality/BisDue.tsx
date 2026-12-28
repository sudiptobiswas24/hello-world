import { count, date } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: string };

const STATES: Record<string, string> = { ok: "In hand", due: "Due", overdue: "Overdue", failed: "Failed" };

function since(row: Row): string {
  if (row.frequency === "lot") return row.lot_codes ? `Lots ${String(row.lot_codes)}` : "";
  if (row.since === null || row.since === undefined) return "";
  return `${count(Number(row.since))} ${String(row.frequency)} of ${count(Number(row.every))}`;
}

/**
 * The scheme of testing on a day (L29): each test of each licensed product, with the last time it passed and what
 * has gone by since. Due in the last tenth of its interval, overdue past it; a test of every lot lists the lots
 * still waiting for it. A test that must pass before marking holds the mark until it does.
 */
export default function BisDue() {
  const columns: Column<Row>[] = [
    { key: "licence_number", label: "Licence", width: "11rem" },
    { key: "sku", label: "Product", width: "9rem" },
    { key: "characteristic", label: "Test", render: (row) => `${String(row.characteristic)} · ${String(row.name)}` },
    { key: "frequency_label", label: "How often", width: "11rem",
      render: (row) => (row.frequency === "lot" ? "Every lot" : `Every ${count(Number(row.every))} ${String(row.frequency)}`) },
    { key: "last_passed_on", label: "Last passed", width: "9rem", render: (row) => (row.last_passed_on ? date(row.last_passed_on as string) : "") },
    { key: "last_lot", label: "On lot", width: "7rem" },
    { key: "since", label: "Since", width: "14rem", render: since },
    { key: "due_on", label: "Due on", width: "9rem", render: (row) => (row.due_on ? date(row.due_on as string) : "") },
    { key: "state", label: "", width: "7rem", render: (row) => STATES[String(row.state)] ?? String(row.state) },
  ];
  return (
    <ReportView<Row[], Row>
      title="BIS tests due"
      endpoint="/api/quality/bis-licences/due/"
      params={[{ key: "on", label: "On", kind: "date", initial: "today", required: true }]}
      rows={(data) => data}
      columns={columns}
      empty="No licence is in force on this day."
    />
  );
}
