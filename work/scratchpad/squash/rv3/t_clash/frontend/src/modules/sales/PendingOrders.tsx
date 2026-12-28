import { useSearchParams } from "react-router";

import { withQuery } from "../../api/client";
import type { Column } from "../../views/DataTable";
import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row {
  id: number; order: number; order_number: string; order_date: string; customer_name: string; rep_name: string;
  item: string; unit: string; ordered: string; delivered: string; invoiced: string; due: string; due_on: string;
  days_late: number; [key: string]: unknown;
}

const ENDPOINT = "/api/sales/pending-orders/";

const PARAMS: ParamDef[] = [
  { key: "customer", label: "Customer", kind: "ref", ref: {
    endpoint: "/api/core/parties/?role_assignments__role=customer", permission: "core.view_party",
    label: (row) => String(row.name), value: (row) => String(row.id) } },
  { key: "rep", label: "Rep", kind: "ref", ref: {
    endpoint: "/api/sales/sales-reps/", permission: "sales.view_salesrep",
    label: (row) => String(row.name), value: (row) => String(row.party) } },
  { key: "item", label: "Item", kind: "ref", ref: {
    endpoint: "/api/inventory/items/", permission: "inventory.view_item",
    label: (row) => `${String(row.sku)} · ${String(row.name)}`, value: (row) => String(row.id) } },
  { key: "late", label: "Show", kind: "choice", choices: [["", "Every open line"], ["true", "Late only"]] },
];

/**
 * Every open line of a confirmed order: what was ordered, delivered and invoiced, what is still due and how many
 * days late it is, oldest due first, with its customer and rep. A rep reads their own customers' lines.
 */
export default function PendingOrders() {
  const [search] = useSearchParams();
  // The workbook asks what the screen asked: the filters are kept in the address by the report.
  const query = Object.fromEntries(PARAMS.map((param) => [param.key, search.get(param.key) ?? ""]));
  const columns: Column<Row>[] = [
    { key: "order_number", label: "Order", width: "9rem" },
    { key: "customer_name", label: "Customer" },
    { key: "rep_name", label: "Rep", width: "9rem" },
    { key: "item", label: "Item" },
    { key: "ordered", label: "Ordered", kind: "quantity", width: "7rem" },
    { key: "delivered", label: "Delivered", kind: "quantity", width: "7rem" },
    { key: "invoiced", label: "Invoiced", kind: "quantity", width: "7rem" },
    { key: "due", label: "Due", kind: "quantity", width: "7rem" },
    { key: "due_on", label: "Due on", kind: "date", width: "8rem" },
    { key: "days_late", label: "Days late", width: "6rem", render: (row) => (row.days_late ? String(row.days_late) : "") },
  ];
  return (
    <ReportView<Row[], Row>
      title="Pending orders"
      endpoint={ENDPOINT}
      params={PARAMS}
      rows={(data) => data}
      columns={columns}
      above={(data) => data.length > 0 ? (
        <p><a className="btn" href={withQuery(ENDPOINT, { ...query, download: "xlsx" })} download>Excel</a></p>
      ) : null}
      empty="Nothing is waiting to ship."
    />
  );
}
