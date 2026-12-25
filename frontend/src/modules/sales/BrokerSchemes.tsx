import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "code", label: "Code" },
  { key: "name", label: "Name" },
  { key: "basis", label: "On", render: (row) => (row.basis === "per_unit" ? "Each unit" : "Percent of value") },
  { key: "rate", label: "Rate", kind: "quantity" },
  { key: "is_active", label: "Active", render: (row) => (row.is_active ? "" : "Inactive") },
];

/** The commissions brokers are usually paid: one is picked on an order, which keeps its basis and rate. */
export default function BrokerSchemes() {
  return (
    <ListView<Row>
      title="Broker schemes"
      noun={["broker scheme", "broker schemes"]}
      endpoint="/api/sales/broker-schemes/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/broker-schemes/${row.id}`}
      searchHint="Code or name"
      create={{ href: "/sales/broker-schemes/new", permission: "sales.add_brokerscheme" }}
    />
  );
}
