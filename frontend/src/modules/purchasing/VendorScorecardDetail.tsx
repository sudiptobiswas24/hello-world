import { Link, useParams, useSearchParams } from "react-router";

import { useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { today } from "../../forms/fields";
import { date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { DataTable, type Column } from "../../views/DataTable";
import { rate } from "./VendorScorecard";

type Row = Record<string, unknown>;

interface Records {
  lines: Row[]; receipts: Row[]; inspections: Row[]; certificates: Row[];
  // Null when withheld: each bill's price and each weight claim go only to whoever reads bills and claims.
  claims: Row[] | null; prices: Row[] | null;
}

interface Scorecard {
  vendor_name: string; vendor_id: number; records: Records | null; order_lines?: number; open_lines?: number;
  value_ordered?: string; value_received?: string; value_returned?: string; fill_rate?: string | null;
  on_time_rate?: string | null; average_days_late?: string; return_rate?: string | null;
  average_lead_days?: string | null; price_variance?: string; rejected_inspections?: number; value_rejected?: string;
  rejected_rate?: string | null; failed_certificates?: number; weight_claims?: number; value_claimed?: string;
}

const yearAgo = () => {
  const [y, m, d] = today().split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d - 365)).toISOString().slice(0, 10);
};

const keyed = (rows: Row[], key: string) => rows.map((row, index) => ({ ...row, id: `${String(row[key])}-${index}` }));

/** A record's number, a link only to whoever may open the record: a link to a refused page offers nothing. */
const linked = (allowed: boolean, to: string, text: unknown) => (allowed ? <Link to={to}>{String(text)}</Link> : String(text));

const lines = (orders: boolean): Column<Row>[] => [
  { key: "order", label: "Order", render: (row) => linked(orders, `/purchasing/orders/${String(row.order_id)}`, row.order) },
  { key: "item", label: "Item" },
  { key: "quantity", label: "Ordered", kind: "quantity", width: "8rem" },
  { key: "received", label: "Received", kind: "quantity", width: "8rem" },
  { key: "uom", label: "Unit", width: "4rem" },
  { key: "value_ordered", label: "Worth ordered", kind: "money", width: "9rem" },
  { key: "value_received", label: "Worth received", kind: "money", width: "9rem" },
  { key: "expected_date", label: "Expected", kind: "date", width: "8rem" },
  { key: "open", label: "Open", width: "4rem", render: (row) => (row.open ? "Open" : "") },
];

const receipts = (open: boolean): Column<Row>[] => [
  { key: "number", label: "Receipt", render: (row) => linked(open, `/purchasing/goods-in/${String(row.receipt)}`, row.number) },
  { key: "date", label: "Date", kind: "date", width: "8rem" },
  { key: "order", label: "Order", width: "9rem" },
  { key: "item", label: "Item" },
  { key: "quantity", label: "Quantity", width: "9rem", render: (row) => `${quantity(String(row.quantity))} ${String(row.uom)}` },
  { key: "value", label: "Worth", kind: "money", width: "9rem" },
  { key: "expected_date", label: "Expected", kind: "date", width: "8rem" },
  { key: "days_late", label: "Days late", width: "6rem", render: (row) => (row.returned ? "Sent back"
    : row.days_late === null ? "No date given" : String(row.days_late)) },
];

const inspections = (open: boolean): Column<Row>[] => [
  { key: "number", label: "Receipt", render: (row) => linked(open, `/purchasing/goods-in/${String(row.receipt)}`, row.number) },
  { key: "inspected_on", label: "Inspected", kind: "date", width: "8rem" },
  { key: "item", label: "Item" },
  { key: "quantity", label: "Rejected", width: "9rem", render: (row) => `${quantity(String(row.quantity))} ${String(row.uom)}` },
  { key: "value", label: "Worth", kind: "money", width: "9rem" },
  { key: "note", label: "Why" },
];

const CERTIFICATES: Column<Row>[] = [
  { key: "number", label: "Certificate", width: "9rem" },
  { key: "supplier_number", label: "Their number", width: "9rem" },
  { key: "lot", label: "Batch", width: "9rem" },
  { key: "issued_on", label: "Issued", kind: "date", width: "8rem" },
  { key: "verdict", label: "Verdict" },
];

const CLAIMS: Column<Row>[] = [
  { key: "number", label: "Claim", render: (row) => <Link to={`/purchasing/weight-claims/${String(row.claim)}`}>{String(row.number)}</Link> },
  { key: "raised_on", label: "Raised", kind: "date", width: "8rem" },
  { key: "receipt_number", label: "Receipt", width: "9rem" },
  { key: "against", label: "Against", width: "7rem" },
  { key: "quantity", label: "Short", kind: "quantity", width: "8rem" },
  { key: "value", label: "Worth", kind: "money", width: "9rem" },
  { key: "status", label: "Status", width: "6rem" },
];

const PRICES: Column<Row>[] = [
  { key: "number", label: "Bill", render: (row) => <Link to={`/purchasing/bills/${String(row.bill)}`}>{String(row.number)}</Link> },
  { key: "order", label: "Order", width: "9rem" },
  { key: "item", label: "Item" },
  { key: "quantity", label: "Quantity", kind: "quantity", width: "8rem" },
  { key: "ordered", label: "Agreed a unit", kind: "money", width: "8rem" },
  { key: "billed", label: "Billed a unit", kind: "money", width: "8rem" },
  { key: "variance", label: "Over the price", kind: "money", width: "9rem" },
];

/** One vendor's scorecard, each figure beside the records it is made of (O725). */
export default function VendorScorecardDetail() {
  const { id } = useParams();
  const [search, setSearch] = useSearchParams();
  const start = search.get("start") ?? yearAgo();
  const end = search.get("end") ?? today();
  const found = useGet<Scorecard>("/api/purchasing/purchasing-reports/vendor-performance-records/",
    { vendor: id ?? "", start, end }, Boolean(id));
  const set = (key: string, value: string) => setSearch((current) => {
    const next = new URLSearchParams(current);
    if (value) next.set(key, value);
    else next.delete(key);
    return next;
  }, { replace: true });
  const { can } = useAccess();
  const card = found.data;
  const records = card?.records;
  const receiptsOpen = can("purchasing.view_goodsreceipt");
  return (
    <section className="report">
      <header className="list-head">
        <h1>{card ? `${card.vendor_name}: scorecard` : "Scorecard"}</h1>
        <label className="inline">Orders from <input type="date" value={start} onChange={(e) => set("start", e.target.value)} /></label>
        <label className="inline">To <input type="date" value={end} onChange={(e) => set("end", e.target.value)} /></label>
        <Link className="btn" to={`/purchasing/vendor-scorecard?start=${start}&end=${end}`}>Every vendor</Link>
      </header>
      {found.isError ? <ErrorPanel error={found.error} retry={() => void found.refetch()} />
        : !card ? <p className="muted">Reading…</p>
        : !records ? <div className="empty"><p>No order was placed with {card.vendor_name} in these days.</p></div>
        : (
          <>
            <dl className="figures" aria-label="Figures">
              <div><dt>Ordered</dt><dd>{money(card.value_ordered!)} on {card.order_lines} lines, {card.open_lines} open</dd></div>
              <div><dt>In full</dt><dd>{rate(card.fill_rate ?? null)}, {money(card.value_received!)} received</dd></div>
              <div><dt>On time</dt><dd>{rate(card.on_time_rate ?? null)}; late by {quantity(card.average_days_late!)} days on average</dd></div>
              <div><dt>Days to deliver</dt><dd>{card.average_lead_days ?? "—"}</dd></div>
              <div><dt>Sent back</dt><dd>{rate(card.return_rate ?? null)}, {money(card.value_returned!)}</dd></div>
              <div><dt>Rejected on inspection</dt><dd>{card.rejected_inspections}, {money(card.value_rejected!)} ({rate(card.rejected_rate ?? null)})</dd></div>
              <div><dt>Certificates outside specification</dt><dd>{card.failed_certificates}</dd></div>
              <div><dt>Weight claims</dt><dd>{card.weight_claims}, {money(card.value_claimed!)}</dd></div>
              <div><dt>Billed over the price</dt><dd>{money(card.price_variance!)}</dd></div>
            </dl>
            <h2>Order lines</h2>
            <DataTable<Row> rows={keyed(records.lines, "line")} columns={lines(can("purchasing.view_purchaseorder"))} empty="No line." />
            <h2>Receipts and returns</h2>
            <DataTable<Row> rows={keyed(records.receipts, "receipt")} columns={receipts(receiptsOpen)} empty="Nothing has come yet." />
            <h2>Rejected on inspection</h2>
            <DataTable<Row> rows={keyed(records.inspections, "inspection")} columns={inspections(receiptsOpen)} empty="Nothing was rejected." />
            <h2>Certificates outside specification</h2>
            <DataTable<Row> rows={keyed(records.certificates, "certificate")} columns={CERTIFICATES} empty="None." />
            <h2>Weight claims</h2>
            {records.claims === null ? <p className="muted" data-testid="claims-withheld">Each claim is shown to whoever reads weight claims.</p>
              : <DataTable<Row> rows={keyed(records.claims, "claim")} columns={CLAIMS} empty="None." />}
            <h2>Billed over the price</h2>
            {records.prices === null ? <p className="muted" data-testid="prices-withheld">Each bill is shown to whoever reads bills.</p>
              : <DataTable<Row> rows={keyed(records.prices, "bill")} columns={PRICES} empty="Every bill at the price agreed." />}
          </>
        )}
      <p className="muted">Every figure is weighted by value: what a unit of its line cost after its discount, in base currency. Printed {date(today())}.</p>
    </section>
  );
}
