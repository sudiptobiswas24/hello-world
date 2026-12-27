import { dateTime, quantity } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Reading { id: number; read_at: string; taken_at: string | null; machine_code: string; kind_label: string; value: string; moved: string; kg: string | null; work_order_number: string; is_reset: boolean; voided_at: string | null; no_run: string; [key: string]: unknown }

const columns: Column<Reading>[] = [
  // When the counter showed it, which decides whose run it is (O813); a reading held through an outage arrives later.
  { key: "read_at", label: "Counter showed", sort: "read_at", width: "11rem", render: (row) => dateTime(row.taken_at ?? row.read_at) },
  { key: "machine_code", label: "Machine", width: "8rem" },
  { key: "kind_label", label: "Counter", width: "11rem" },
  { key: "value", label: "Reads", kind: "quantity", width: "10rem", render: (row) => quantity(row.value, 3) },
  { key: "moved", label: "Moved", kind: "quantity", width: "8rem", render: (row) => (row.is_reset ? "Reset" : quantity(row.moved, 3)) },
  { key: "kg", label: "Kilogrammes", kind: "quantity", width: "9rem", render: (row) => (row.kg === null ? "" : quantity(row.kg, 3)) },
  { key: "work_order_number", label: "Run", render: (row) => row.work_order_number || row.no_run },
  { key: "voided_at", label: "", width: "6rem", render: (row) => (row.voided_at ? "Voided" : "") },
];

/** Every reading the machines' counters posted (L25), and the resets a supervisor recorded. */
export default function CounterReadings() {
  return (
    <ListView<Reading>
      title="Counter readings"
      noun={["reading", "readings"]}
      endpoint="/api/manufacturing/counter-readings/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/plant/counter-readings/${row.id}`}
      searchHint="Machine or run"
      facets={[{ label: "Standing", params: { voided_at__isnull: "true" } }, { label: "Resets", params: { is_reset: "true" } }]}
      create={{ href: "/plant/counter-readings/new", permission: "manufacturing.change_counterreading" }}
    />
  );
}
