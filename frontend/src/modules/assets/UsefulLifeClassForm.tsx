import { RecordScreen } from "../../views/RecordScreen";

/**
 * A class of asset in Schedule II Part C, and the life the law gives it from each day it set one, with its source.
 * Only reference: a category is charged at its own dated life, which starts at Part C's.
 */
export default function UsefulLifeClassForm() {
  return (
    <RecordScreen
      endpoint="/api/assets/life-classes/"
      back="/accounts/useful-lives"
      backLabel="Useful lives (Schedule II)"
      newTitle="New class of asset"
      heading={(row) => `${String(row.part_c || row.code || "")} · ${String(row.name ?? "")}`}
      permissions={{ add: "assets.add_usefullifeclass", change: "assets.change_usefullifeclass", delete: "assets.delete_usefullifeclass" }}
      fields={[
        { key: "code", label: "Code" },
        { key: "part_c", label: "Where Part C lists it", hint: "As IV(i)(a)" },
        { key: "name", label: "Class of asset", wide: true },
        { key: "extra_shift", label: "Earns extra shift depreciation", kind: "bool", initial: false,
          hint: "Off where Part C marks it NESD: no extra for double or triple shift" },
        { key: "life_years", label: "Life today (years)", readOnly: true },
      ]}
      panels={[{
        title: "Lives", permission: "assets.view_usefullife", endpoint: "/api/assets/useful-lives/",
        query: (row) => ({ life_class: String(row.id) }),
        columns: [
          { key: "applies_from", label: "From", kind: "date", width: "9rem" },
          { key: "life_years", label: "Years", width: "6rem" },
          { key: "authority", label: "Source" },
        ],
        adder: { label: "Add a life", permission: "assets.add_usefullife", url: () => "/api/assets/useful-lives/",
          fields: [
            { key: "applies_from", label: "From", kind: "date" },
            { key: "life_years", label: "Years", kind: "integer" },
            { key: "authority", label: "Source", wide: true, hint: "The Act, the schedule, the notification" },
          ],
          body: (values, row) => ({ ...values, life_class: row.id }) },
        remover: { permission: "assets.delete_usefullife", url: (row) => `/api/assets/useful-lives/${row.id}/` },
      }]}
    />
  );
}
