import { quantity } from "../../lib/format";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { item: string; warehouse: string; quantity: string; oldest_days: number | null; buckets: Record<string, string>; [key: string]: unknown }
interface Data { as_of: string; labels: string[]; rows: Row[] }

const PARAMS: ParamDef[] = [{ key: "as_of", label: "As at", kind: "date", initial: "today" }];
// The server's buckets (reports.DEFAULT_BUCKETS): the columns follow the labels it answers with.
const LABELS = ["0-30", "31-60", "61-90", "91-180", "180+"];

/** How long what is on the shelf has been there, oldest first: what to use, sell or write down next. */
export default function StockAgeing() {
  return (
    <ReportView<Data, Row>
      title="Stock ageing"
      endpoint="/api/inventory/stock-reports/aging/"
      params={PARAMS}
      rows={(data) => data.rows.map((row, index) => ({ ...row, id: index }))}
      columns={[
        { key: "item", label: "Item" },
        { key: "warehouse", label: "Warehouse", width: "8rem" },
        { key: "quantity", label: "On hand", kind: "quantity", render: (row) => quantity(row.quantity) },
        ...LABELS.map((label) => ({ key: `b-${label}`, label: `${label} days`, kind: "quantity" as const,
          render: (row: Row) => (row.buckets?.[label] ? quantity(row.buckets[label]) : "") })),
        { key: "oldest_days", label: "Oldest, days", width: "7rem", render: (row) => (row.oldest_days == null ? "" : String(row.oldest_days)) },
      ]}
      empty="Nothing on the shelf."
    />
  );
}
