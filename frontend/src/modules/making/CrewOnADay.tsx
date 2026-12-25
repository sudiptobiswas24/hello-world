import { quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

const PARAMS: ParamDef[] = [
  { key: "centre", label: "Work centre", kind: "ref", required: true,
    ref: { endpoint: "/api/manufacturing/work-centres/", permission: "manufacturing.view_workcentre",
      label: (row) => `${String(row.code)} · ${String(row.name)}`, value: (row) => String(row.id) } },
  { key: "date", label: "On", kind: "date", initial: "today", required: true },
];

/**
 * Who is crewed on a section on a day, shift by shift, after leave, and how many of its machines that many heads
 * can run (manning.heads, manned_machines): the machine minutes the crew gives the day, which is what the plan can
 * load, not the minutes the machines could run.
 */
export default function CrewOnADay() {
  const columns: Column<Row>[] = [
    { key: "shift", label: "Shift", width: "8rem" },
    { key: "heads", label: "Heads", kind: "quantity", width: "8rem", render: (row) => quantity(row.heads as string) },
    { key: "machines_crewed", label: "Machines it runs", kind: "quantity", width: "10rem",
      render: (row) => quantity(String(row.machines_crewed)) },
  ];
  return (
    <ReportView<Row, Row>
      title="Crew on a day"
      endpoint={(values) => (values.centre ? `/api/manufacturing/work-centres/${values.centre}/crew/` : null)}
      params={PARAMS}
      send={(values) => ({ date: values.date })}
      rows={(data) => ((data.shifts as Row[]) ?? []).map((row, index) => ({ ...row, id: index + 1 }))}
      columns={columns}
      above={(data) => <p className="note" role="note">Machine minutes the crew gives the day: {quantity(data.minutes as string, 0)}</p>}
      waiting="Choose a work centre."
      empty="No shift is in use."
    />
  );
}
