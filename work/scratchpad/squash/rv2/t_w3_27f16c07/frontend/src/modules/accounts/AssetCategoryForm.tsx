import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

export const METHODS: [string, string][] = [
  ["schedule_ii_slm", "Straight line, Schedule II"],
  ["schedule_ii_wdv", "Written-down value, Schedule II"],
  ["straight_line", "Straight line, whole months"],
  ["none", "Not depreciated"],
];
const LIFE_CLASS: FieldDef["ref"] = {
  endpoint: "/api/assets/life-classes/", permission: "assets.view_usefullifeclass",
  label: (row: Row) => `${String(row.part_c || row.code)} · ${String(row.name)}${row.life_years ? ` · ${String(row.life_years)} years` : ""}`,
};
const ACCOUNT: FieldDef["pick"] = { endpoint: "/api/accounting/accounts/", permission: "accounting.view_account", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/**
 * A kind of asset: the accounts it is booked to, and how and over how long it is depreciated. Under Schedule II
 * its life is dated: a change of life is a new row from the first of a month, and moves only months not yet charged.
 */
export default function AssetCategoryForm() {
  return (
    <RecordScreen
      endpoint="/api/assets/categories/"
      back="/accounts/asset-categories"
      backLabel="Asset categories"
      newTitle="New asset category"
      heading={(row) => String(row.code ?? "") + " · " + String(row.name ?? "")}
      state={(row) => (row.is_active === false ? { label: "Inactive", tone: "draft" } : null)}
      permissions={{ add: "assets.add_assetcategory", change: "assets.change_assetcategory", delete: "assets.delete_assetcategory" }}
      fields={[
        { key: "code", label: "Code" },
        { key: "name", label: "Name" },
        { key: "asset_account", label: "Asset account", kind: "pick", pick: ACCOUNT, hint: "What the asset cost (an asset)" },
        { key: "accumulated_account", label: "Accumulated account", kind: "pick", pick: ACCOUNT, hint: "Depreciation charged to date (a contra-asset)" },
        { key: "expense_account", label: "Expense account", kind: "pick", pick: ACCOUNT, hint: "This period's depreciation (an expense)" },
        { key: "disposal_account", label: "Disposal account", kind: "pick", pick: ACCOUNT, hint: "Gain or loss on disposal" },
        { key: "proceeds_account", label: "Proceeds account", kind: "pick", pick: ACCOUNT,
          hint: "Where a buyer's debt for an asset sold waits for the sale invoice (an asset account, not a bank)" },
        { key: "default_life_months", label: "Default life months", kind: "integer", initial: 60,
          hint: "Under Schedule II, the life is the category's dated one below" },
        { key: "method", label: "Method", kind: "choice", choices: METHODS, initial: "schedule_ii_slm" },
        { key: "life_class", label: "Schedule II Part C class", kind: "ref", ref: LIFE_CLASS,
          hint: "What its life is measured against, and whether it earns extra shift depreciation" },
        { key: "residual_percent", label: "Residual value (% of cost)", kind: "decimal", places: 2, initial: "5",
          hint: "Schedule II: not above 5% without a justification the notes disclose" },
        { key: "residual_justification", label: "Why the residual is above 5%", wide: true },
        { key: "is_active", label: "Active", kind: "bool", initial: true },
      ]}
      panels={[{
        title: "Useful lives", permission: "assets.view_categorylife", endpoint: "/api/assets/category-lives/",
        query: (category) => ({ category: String(category.id) }),
        columns: [
          { key: "applies_from", label: "From", kind: "date", width: "9rem" },
          { key: "life_months", label: "Months", width: "7rem" },
          { key: "statutory_months", label: "Part C", width: "7rem", render: (row) => (row.statutory_months == null ? "—" : String(row.statutory_months)) },
          { key: "justification", label: "Why it differs from Part C" },
        ],
        adder: { label: "Add a life", permission: "assets.add_categorylife", url: () => "/api/assets/category-lives/",
          fields: [
            { key: "applies_from", label: "From the first of", kind: "date",
              hint: "A change applies to months not yet charged, never to those already charged" },
            { key: "life_months", label: "Months", kind: "integer", hint: "Part C's, if left empty" },
            { key: "justification", label: "Why it differs from Part C", wide: true },
          ],
          body: (values, category) => ({ ...values, category: category.id }) },
        remover: { permission: "assets.delete_categorylife", url: (row) => `/api/assets/category-lives/${row.id}/` },
      }]}
    />
  );
}
