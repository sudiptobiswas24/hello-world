import { Link, useSearchParams } from "react-router";

import { withQuery } from "../../api/client";
import { date } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row {
  id: number; order: number; order_number: string; order_date: string; vendor_name: string; buyer_name: string;
  item: string; unit: string; warehouse: string; ordered: string; received: string; billed: string; open: string;
  due_on: string; dated: boolean; days_late: number; [key: string]: unknown;
}

const ENDPOINT = "/api/purchasing/pending-order-lines/";

const PARAMS: ParamDef[] = [
  { key: "vendor", label: "Vendor", kind: "ref", ref: {
    endpoint: "/api/core/parties/?role_assignments__role=vendor", permission: "core.view_party",
    label: (row) => String(row.name), value: (row) => String(row.id) } },
  { key: "buyer", label: "Buyer", kind: "ref", ref: {
    endpoint: "/api/core/parties/?role_assignments__role=employee", permission: "core.view_party",
    label: (row) => String(row.name), value: (row) => String(row.id) } },
  { key: "item", label: "Item", kind: "ref", ref: {
    endpoint: "/api/inventory/items/", permission: "inventory.view_item",
    label: (row) => `${String(row.sku)} · ${String(row.name)}`, value: (row) => String(row.id) } },
  { key: "late", label: "Show", kind: "choice", choices: [["", "Every open line"], ["true", "Overdue only"]] },
];

/**
 * Every line of a confirmed purchase order its vendor still owes: what was ordered, received (less returns) and
 * billed (less debit notes), what is still to come, when it was due and how many days late, oldest due first, with
 * its vendor and buyer. A line the vendor gave no day for is owed from its order's date, and says so.
 */
export default function PendingOrderLines() {
  const [search] = useSearchParams();
  // The workbook asks what the screen asked: the filters are kept in the address by the report.
  const query = Object.fromEntries(PARAMS.map((param) => [param.key, search.get(param.key) ?? ""]));
  const columns: Column<Row>[] = [
    { key: "order_number", label: "Order", width: "9rem",
      render: (row) => <Link to={`/purchasing/orders/${row.order}`}>{row.order_number}</Link> },
    { key: "vendor_name", label: "Vendor" },
    { key: "buyer_name", label: "Buyer", width: "9rem" },
    { key: "item", label: "Item" },
    { key: "ordered", label: "Ordered", kind: "quantity", width: "7rem" },
    { key: "received", label: "Received", kind: "quantity", width: "7rem" },
    { key: "billed", label: "Billed", kind: "quantity", width: "7rem" },
    { key: "open", label: "Open", kind: "quantity", width: "7rem" },
    { key: "due_on", label: "Due on", width: "9rem",
      render: (row) => (row.dated ? date(row.due_on) : `${date(row.due_on)} (ordered)`) },
    { key: "days_late", label: "Days late", width: "6rem", render: (row) => (row.days_late ? String(row.days_late) : "") },
  ];
  return (
    <ReportView<Row[], Row>
      title="Pending order lines"
      endpoint={ENDPOINT}
      params={PARAMS}
      rows={(data) => data}
      columns={columns}
      above={(data) => data.length > 0 ? (
        <p><a className="btn" href={withQuery(ENDPOINT, { ...query, download: "xlsx" })} download>Excel</a></p>
      ) : null}
      empty="No vendor owes anything on a confirmed order."
    />
  );
}
