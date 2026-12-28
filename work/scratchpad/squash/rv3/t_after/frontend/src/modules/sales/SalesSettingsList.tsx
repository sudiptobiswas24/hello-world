import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

// One record, made the first time it is read.
const columns: Column<Row>[] = [{ key: "id", label: "Settings", render: () => "Sales settings" }];

/** Which charge is freight, and where samples, brokerage and tender deposits land: kept by the controller. */
export default function SalesSettingsList() {
  return (
    <ListView<Row>
      title="Sales settings"
      noun={["sales settings", "sales settings"]}
      endpoint="/api/sales/sales-settings/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/sales-settings/${row.id}`}
      searchHint="Nothing to search"
    />
  );
}
