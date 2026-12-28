import { date, money, quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: number };

/**
 * Electricity drawn with nothing booked against it, reading by reading (energy.idle_energy): a loom left running
 * through a stoppage, a compressor nobody switched off. The units at the tariff in force that day.
 */
export default function IdleEnergy() {
  const columns: Column<Row>[] = [
    { key: "meter", label: "Meter", width: "9rem" },
    { key: "serves", label: "Serves" },
    { key: "shift_date", label: "Day", width: "8rem", render: (row) => date(String(row.shift_date)) },
    { key: "shift", label: "Shift", width: "5rem", render: (row) => String(row.shift ?? "") },
    { key: "kwh", label: "Units (kWh)", kind: "quantity", width: "9rem", render: (row) => quantity(row.kwh as string, 3) },
    { key: "cost", label: "At the tariff", kind: "money", width: "9rem", render: (row) => (row.cost === null ? "No tariff" : money(row.cost as string)) },
  ];
  return (
    <ReportView<Row[], Row>
      title="Electricity with nothing booked"
      endpoint="/api/manufacturing/energy-meters/idle/"
      params={[
        { key: "start", label: "From", kind: "date", initial: "month-start", required: true },
        { key: "end", label: "To", kind: "date", initial: "today", required: true },
      ]}
      rows={(data) => data.map((row, index) => ({ ...row, id: index + 1 }))}
      columns={columns}
      empty="Every unit in these days went to a run."
    />
  );
}
