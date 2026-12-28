import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "tan", label: "TAN", width: "9rem" },
  { key: "name", label: "Deductor as Form 26AS names it" },
  { key: "customer_name", label: "Customer" },
];

/** The TAN register: which customer each deductor in Form 26AS is. A hand match learns its TAN here. */
export default function DeductorTans() {
  return (
    <ListView<Row>
      title="Deductor TANs"
      noun={["TAN", "TANs"]}
      endpoint="/api/gst/deductor-tans/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/deductor-tans/${row.id}`}
      searchHint="TAN, deductor or customer"
      create={{ href: "/accounts/deductor-tans/new", permission: "gst.add_deductortan" }}
    />
  );
}
