import { Link } from "react-router";

import { dateTime, quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

/**
 * The last reading of every machine's counter (L25): what each bridge said last, when, and the run it counted for.
 * A counter that has not posted for a while is a bridge to look at before the morning's figures are read.
 */
export default function MachineCounters() {
  const columns: Column<Row>[] = [
    { key: "machine_code", label: "Machine", width: "9rem", render: (row) => <Link to={`/plant/counter-readings/${row.id}`}>{String(row.machine_code)}</Link> },
    { key: "kind_label", label: "Counter", width: "12rem" },
    { key: "value", label: "Reads", kind: "quantity", width: "11rem", render: (row) => quantity(row.value as string, 3) },
    { key: "read_at", label: "Last read", width: "11rem", render: (row) => dateTime((row.taken_at ?? row.read_at) as string) },
    { key: "moved", label: "Moved", kind: "quantity", width: "9rem", render: (row) => (row.is_reset ? "Reset" : quantity(row.moved as string, 3)) },
    { key: "work_order_number", label: "Run", render: (row) => String(row.work_order_number || row.no_run || "") },
  ];
  return (
    <ReportView<Row[], Row>
      title="Machine counters"
      endpoint="/api/manufacturing/counter-readings/latest/"
      params={[]}
      rows={(data) => data}
      columns={columns}
      empty="No counter has posted a reading yet."
    />
  );
}
