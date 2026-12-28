import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "form", label: "Form", width: "6rem" },
  { key: "quarter_start", label: "Quarter from", kind: "date", width: "9rem" },
  { key: "quarter_end", label: "To", kind: "date", width: "9rem" },
  { key: "due_on", label: "Due", kind: "date", width: "9rem" },
  { key: "filed_on", label: "Filed", kind: "date", width: "9rem" },
  { key: "late_days", label: "Days late", width: "7rem" },
  { key: "receipt", label: "Receipt" },
];

/** Each quarter's TDS or TCS statement as filed: the day decides its s.234E fee. Corrected on the portal, not here. */
export default function TdsStatements() {
  return (
    <ListView<Row>
      title="TDS statements filed"
      noun={["statement", "statements"]}
      endpoint="/api/gst/tds-statements/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/tds-statements/${row.id}`}
      searchHint="Receipt number"
      create={{ href: "/accounts/tds-statements/new", permission: "accounting.add_tdsstatement" }}
    />
  );
}
