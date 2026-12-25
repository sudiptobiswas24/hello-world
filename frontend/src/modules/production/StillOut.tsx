import { date, quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

/**
 * What is out with job workers on a day, when it must be back and whether that day has passed (jobwork.still_out):
 * goods sent under a challan that do not return within the year are a supply on which GST falls due.
 */
export default function StillOut() {
  const columns: Column<Row>[] = [
    { key: "challan", label: "Challan", width: "10rem" },
    { key: "challan_date", label: "Sent", kind: "date", width: "8rem" },
    { key: "job_worker", label: "Job worker" },
    { key: "description", label: "What" },
    { key: "outstanding", label: "Still out", kind: "quantity", width: "8rem", render: (row) => quantity(row.outstanding as string) },
    { key: "due_back_by", label: "Due back by", width: "9rem",
      render: (row) => (row.overdue ? <span className="pill pill-warn">{date(String(row.due_back_by))}</span> : date(String(row.due_back_by))) },
  ];
  return (
    <ReportView<Row[], Row>
      title="Job work still out"
      endpoint="/api/manufacturing/job-work-challans/still-out/"
      params={[{ key: "as_of", label: "On", kind: "date", initial: "today", required: true }]}
      rows={(data) => data.map((row, index) => ({ ...row, id: index + 1 }))}
      columns={columns}
      empty="Nothing is out with a job worker on that day."
    />
  );
}
