import { count } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Test { id: number; licence_number: string; characteristic_code: string; characteristic_name: string; item_sku: string; frequency: string; every: number | null; before_marking: boolean; is_active: boolean; [key: string]: unknown }

const columns: Column<Test>[] = [
  { key: "licence_number", label: "Licence", width: "12rem" },
  { key: "characteristic_code", label: "Test", sort: "characteristic__code", render: (row) => `${row.characteristic_code} · ${row.characteristic_name}` },
  { key: "item_sku", label: "Product", width: "10rem", render: (row) => row.item_sku || "Every product" },
  { key: "frequency", label: "How often", width: "12rem", render: (row) => (row.frequency === "lot" ? "Every lot" : `Every ${count(row.every ?? 0)} ${row.frequency}`) },
  { key: "before_marking", label: "Before marking", width: "8rem", render: (row) => (row.before_marking ? "Yes" : "No, periodic") },
];

/** Every licence's scheme of testing (L29), one row a test. */
export default function BisTests() {
  return (
    <ListView<Test>
      title="BIS scheme of testing"
      noun={["test", "tests"]}
      endpoint="/api/quality/bis-tests/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/quality/bis-tests/${row.id}`}
      searchHint="Test, clause or licence"
      facets={[{ label: "In the scheme", params: { is_active: "true" } }]}
      create={{ href: "/quality/bis-tests/new", permission: "quality.add_bistest" }}
    />
  );
}
