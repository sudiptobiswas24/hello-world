import { ListView, type Column } from "../../views/ListView";
import { SCHEME, SCHEMES } from "./incentiveRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "scheme", label: "Scheme", render: (row) => SCHEME[String(row.scheme)] ?? String(row.scheme) },
  { key: "tariff_code", label: "Tariff line" },
  { key: "valid_from", label: "From", kind: "date", sort: "valid_from" },
  { key: "rate_percent", label: "% of FOB" },
  { key: "cap_per_unit", label: "Capped at", render: (row) => (row.cap_per_unit ? `${String(row.cap_per_unit)} a ${String(row.cap_unit)}` : "") },
  { key: "citation", label: "Source" },
  { key: "confirmed", label: "Confirmed", render: (row) => (row.confirmed ? "Yes" : "Not yet") },
];

/** RoDTEP (Appendix 4R) and drawback (the All Industry Rates) by tariff line, from a day, with where each comes from. */
export default function IncentiveRates() {
  return (
    <ListView<Row>
      title="Export incentive rates"
      noun={["rate", "rates"]}
      endpoint="/api/sales/incentive-rates/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/incentive-rates/${row.id}`}
      searchHint="Tariff line or source"
      facets={SCHEMES.map(([value, label]) => ({ label, params: { scheme: value } }))}
      create={{ href: "/sales/incentive-rates/new", permission: "sales.add_incentiverate" }}
    />
  );
}
