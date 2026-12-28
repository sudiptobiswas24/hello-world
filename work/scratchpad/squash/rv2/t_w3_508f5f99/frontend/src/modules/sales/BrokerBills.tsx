import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "Number" },
  { key: "bill_date", label: "Date", kind: "date", sort: "bill_date" },
  { key: "broker_name", label: "Broker" },
  { key: "reference", label: "Their bill" },
  { key: "amount", label: "Commission", kind: "money" },
  { key: "tds_amount", label: "TDS", kind: "money" },
  { key: "net", label: "Owed", kind: "money" },
  { key: "voided_on", label: "", render: (row) => (row.voided_on ? "Voided" : "") },
];

/** Brokers' bills for the commission accrued: tax deducted under 194H once their year passes the threshold. */
export default function BrokerBills() {
  return (
    <ListView<Row>
      title="Broker bills"
      noun={["broker bill", "broker bills"]}
      endpoint="/api/sales/broker-bills/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/broker-bills/${row.id}`}
      searchHint="Number, their bill or broker"
      facets={[{ label: "Standing", params: { voided_entry__isnull: "true" } }]}
      create={{ href: "/sales/broker-bills/new", permission: "sales.add_brokerbill" }}
    />
  );
}
