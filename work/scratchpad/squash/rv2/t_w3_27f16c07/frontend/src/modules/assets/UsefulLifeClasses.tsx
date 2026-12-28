import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "part_c", label: "Part C", width: "8rem" },
  { key: "code", label: "Code", width: "9rem" },
  { key: "name", label: "Class of asset" },
  { key: "life_years", label: "Life (years)", width: "8rem", render: (row) => (row.life_years == null ? "—" : String(row.life_years)) },
  { key: "extra_shift", label: "Extra shift", width: "8rem", render: (row) => (row.extra_shift ? "Yes" : "NESD") },
];

/** Schedule II Part C: the classes of asset the law gives a useful life, against which each category's life is set. */
export default function UsefulLifeClasses() {
  return (
    <ListView<Row>
      title="Useful lives (Schedule II)"
      noun={["class of asset", "classes of asset"]}
      endpoint="/api/assets/life-classes/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/accounts/useful-lives/${row.id}`}
      searchHint="Part C entry, code or name"
      create={{ href: "/accounts/useful-lives/new", permission: "assets.add_usefullifeclass" }}
    />
  );
}
