import { ListView, type Column } from "../../views/ListView";
import { LICENCE_KIND, LICENCE_KINDS, LICENCE_STATUS } from "./licenceRefs";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "number", label: "Licence" },
  { key: "kind", label: "Kind", render: (row) => LICENCE_KIND[String(row.kind)] ?? String(row.kind) },
  { key: "issued_on", label: "Issued", kind: "date", sort: "issued_on" },
  { key: "eo_ends", label: "Export by", kind: "date", sort: "eo_ends" },
  { key: "obligation_value", label: "Obligation", kind: "money" },
  { key: "discharged_value", label: "Exported", kind: "money" },
  { key: "value_left", label: "Left", kind: "money" },
  { key: "status", label: "Status", render: (row) => LICENCE_STATUS[String(row.status)] ?? String(row.status) },
];

/** Advance Authorisation and EPCG licences: what each lets the plant import free of duty and what it must export. */
export default function Licences() {
  return (
    <ListView<Row>
      title="Export licences"
      noun={["licence", "licences"]}
      endpoint="/api/purchasing/licences/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/purchasing/licences/${row.id}`}
      searchHint="Licence number, product or port"
      facets={[...LICENCE_KINDS.map(([value, label]) => ({ label, params: { kind: value, status: "open" } })),
        { label: "Redeemed", params: { status: "redeemed" } }]}
      create={{ href: "/purchasing/licences/new", permission: "purchasing.add_licence" }}
    />
  );
}
