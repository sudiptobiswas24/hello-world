import { date, quantity } from "../../lib/format";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { lot: string; item: string; quantity: string; expires_on: string; expired: boolean; held_because: string; [key: string]: unknown }

const PARAMS: ParamDef[] = [{ key: "before", label: "Going off before", kind: "date", required: true }];

/** Batches that go off before a date and still have stock: what to use first, move, or decide to write off. */
export default function LotsExpiring() {
  return (
    <ReportView<Row[], Row>
      title="Batches expiring"
      endpoint="/api/inventory/lots/expiring/"
      params={PARAMS}
      rows={(data) => data.map((row) => ({ ...row, id: row.lot }))}
      columns={[
        { key: "lot", label: "Batch", width: "10rem" },
        { key: "item", label: "Item" },
        { key: "quantity", label: "On hand", kind: "quantity", render: (row) => quantity(row.quantity) },
        { key: "expires_on", label: "Goes off", width: "8rem", render: (row) => date(row.expires_on) },
        { key: "expired", label: "State", width: "7rem", render: (row) => (row.expired ? "Expired" : "Good") },
        { key: "held_because", label: "Held", render: (row) => row.held_because || "" },
      ]}
      empty="Nothing goes off before then."
    />
  );
}
