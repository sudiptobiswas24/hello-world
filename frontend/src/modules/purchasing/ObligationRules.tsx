import { ListView, type Column } from "../../views/ListView";
import { LICENCE_KIND } from "./licenceRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "kind", label: "Kind", render: (row) => LICENCE_KIND[String(row.kind)] ?? String(row.kind) },
  { key: "valid_from", label: "Issued from", kind: "date", sort: "valid_from" },
  { key: "months", label: "Months to export" },
  { key: "multiple", label: "Times the duty saved", render: (row) => String(row.multiple ?? "") },
  { key: "first_block_months", label: "First block", render: (row) => (row.first_block_months ? `${String(row.first_block_percent)}% in ${String(row.first_block_months)} months` : "") },
  { key: "citation", label: "Source" },
  { key: "confirmed", label: "Confirmed", render: (row) => (row.confirmed ? "Yes" : "Not yet") },
];

/** How long a licence issued from a day has to export, and EPCG's multiple, as dated data with its source. */
export default function ObligationRules() {
  return (
    <ListView<Row>
      title="Export obligation rules"
      noun={["rule", "rules"]}
      endpoint="/api/purchasing/obligation-rules/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/purchasing/obligation-rules/${row.id}`}
      searchHint="Source"
      create={{ href: "/purchasing/obligation-rules/new", permission: "purchasing.add_obligationrule" }}
    />
  );
}
