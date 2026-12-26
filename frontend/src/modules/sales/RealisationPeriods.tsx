import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "shipped_from", label: "Goods shipped from", kind: "date", sort: "shipped_from" },
  { key: "months", label: "Months to realise" },
  { key: "citation", label: "Source" },
  { key: "confirmed", label: "Confirmed", render: (row) => (row.confirmed ? "Yes" : "Not yet") },
];

/** The FEMA period for realising export proceeds, as dated data with the regulation it comes from. */
export default function RealisationPeriods() {
  return (
    <ListView<Row>
      title="FEMA realisation periods"
      noun={["realisation period", "realisation periods"]}
      endpoint="/api/sales/realisation-periods/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/realisation-periods/${row.id}`}
      searchHint="Source"
      create={{ href: "/sales/realisation-periods/new", permission: "sales.add_realisationperiod" }}
    />
  );
}
