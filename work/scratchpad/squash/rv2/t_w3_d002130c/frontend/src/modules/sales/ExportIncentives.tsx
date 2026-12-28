import { ListView, type Column } from "../../views/ListView";
import { INCENTIVE_STATUS, SCHEME, SCHEMES } from "./incentiveRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "sb_number", label: "Shipping bill" },
  { key: "sb_date", label: "Shipped", kind: "date" },
  { key: "invoice_number", label: "Invoice" },
  { key: "customer_name", label: "Buyer" },
  { key: "scheme", label: "Scheme", render: (row) => SCHEME[String(row.scheme)] ?? String(row.scheme) },
  { key: "booked_on", label: "Booked", kind: "date", sort: "booked_on" },
  { key: "amount", label: "Booked", kind: "money", sort: "amount" },
  { key: "outstanding", label: "Outstanding", kind: "money" },
  { key: "status", label: "Status", render: (row) => INCENTIVE_STATUS[String(row.status)] ?? String(row.status) },
];

/** RoDTEP and drawback booked on each shipping bill at its rate, and what customs have credited of each. */
export default function ExportIncentives() {
  return (
    <ListView<Row>
      title="Export incentives"
      noun={["incentive", "incentives"]}
      endpoint="/api/sales/export-incentives/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/export-incentives/${row.id}`}
      searchHint="Shipping bill, invoice or tariff line"
      facets={[...SCHEMES.map(([value, label]) => ({ label, params: { scheme: value, voided_on__isnull: "true" } })),
        { label: "Void", params: { voided_on__isnull: "false" } }]}
      create={{ href: "/sales/export-incentives/new", permission: "sales.add_exportincentive" }}
    />
  );
}
