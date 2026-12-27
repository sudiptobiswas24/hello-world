import { money } from "../../lib/format";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { PARTY } from "./refs";

type Row = Record<string, unknown>;

const CATEGORY: FieldDef["ref"] = { endpoint: "/api/assets/categories/", permission: "assets.view_assetcategory", label: (row: Row) => String(row.name || row.code) };
const VENDOR: FieldDef["pick"] = {
  endpoint: "/api/core/parties/", permission: "core.view_party", query: { role_assignments__role: "vendor" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};
const MONEY_ACCOUNT: FieldDef["pick"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account",
  query: { holds_money: "true", is_active: "true", account_type: "asset" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};
interface SaleInvoice { entry: number; reference: string; date: string; invoiced: string }
const invoiced = (row: Row) => ((row.sale_invoices as SaleInvoice[] | undefined) ?? [])
  .map((line) => `${line.reference || `entry ${line.entry}`} ${money(line.invoiced)}`).join("; ") || "—";
const MACHINE: FieldDef["pick"] = {
  endpoint: "/api/assets/assets/", permission: "assets.view_fixedasset",
  label: (row: Row) => `${String(row.number || "Draft")} · ${String(row.name)}`,
};
const draft = (row: Row) => row.status === "draft";
const machine = (row: Row) => !row.parent;
const inService = (row: Row) => row.status === "in_service";
const disposed = (row: Row) => row.status === "disposed";
// What the old system had depreciated: corrected on a draft typed in by hand, which has posted nothing (O266);
// a draft from a bill has posted its capitalisation, and carries none.
const capitalised = (row: Row) => Boolean(row.capitalisation_entry);

/**
 * A machine, a building, a vehicle: capitalised at cost, depreciated
 * monthly from the day it went into service, and taken off the books when
 * it goes. Each of those posts, and takes the right to post.
 */
export default function AssetForm() {
  return (
    <RecordScreen
      endpoint="/api/assets/assets/"
      extras="assets.fixedasset"
      back="/accounts/assets"
      backLabel="Fixed assets"
      newTitle="New fixed asset"
      heading={(row) => `${String(row.number || "Draft")} · ${String(row.name ?? "")}`}
      state={(row) => ({ label: String(row.status ?? "").replace(/_/g, " "), tone: draft(row) ? "draft" : inService(row) ? "open" : "done" })}
      permissions={{ add: "assets.add_fixedasset", change: "assets.change_fixedasset", delete: "assets.delete_fixedasset" }}
      editable={draft}
      fields={[
        { key: "name", label: "Name" },
        { key: "category", label: "Category", kind: "ref", ref: CATEGORY },
        { key: "vendor", label: "Bought from", kind: "pick", pick: VENDOR, show: (row) => String(row.vendor_name || "—") },
        { key: "acquisition_date", label: "Bought on", kind: "date" },
        { key: "cost", label: "Cost", kind: "money" },
        { key: "salvage_value", label: "Residual value", kind: "money",
          hint: "The category's percentage of cost (5% under Schedule II), if left empty" },
        { key: "life_months", label: "Life (months)", kind: "integer",
          hint: "The category's, if left empty; under Schedule II a machine follows its category's dated life, a component keeps its own" },
        { key: "parent", label: "Component of", kind: "pick", pick: MACHINE, show: (row) => String(row.parent_number || "—"),
          // Split off a capitalised machine, it stands on that machine's capitalisation: the server refuses a move,
          // and Rejoin (on the machine's Components) is its way back.
          createOnly: (row) => Boolean(row.split_off),
          hint: "A significant part with a life of its own, depreciated separately (Schedule II); a part split off its machine stays on it until rejoined" },
        { key: "replaced_part", label: "Replaces", kind: "pick", pick: MACHINE, show: (row) => String(row.replaced_part_number || "—"),
          hint: "The part of the same machine it takes the place of: that one goes off at its book value as this goes into service" },
        { key: "life_class_name", label: "Part C class", readOnly: true },
        { key: "retired_by_number", label: "Taken off with", readOnly: true, show: (row) => String(row.retired_by_number || "—") },
        { key: "in_service_date", label: "In service from", readOnly: true, kind: "date" },
        { key: "depreciated_before", label: "Depreciated elsewhere until", kind: "date", createOnly: capitalised,
          hint: "Brought in at go-live: the old system's months, carried in the opening balances" },
        { key: "opening_depreciation", label: "Depreciated elsewhere", kind: "money", createOnly: capitalised, initial: "0",
          hint: "What the old system had charged by that date" },
        { key: "accumulated", label: "Depreciated so far", readOnly: true, kind: "money" },
        { key: "net_book_value", label: "Book value", readOnly: true, kind: "money" },
        { key: "monthly_charge", label: "A month's charge", readOnly: true, kind: "money" },
        { key: "disposed_on", label: "Disposed of", readOnly: true, kind: "date" },
        { key: "disposal_proceeds", label: "Sold for", readOnly: true, kind: "money" },
        { key: "buyer_name", label: "Sold to", readOnly: true },
        { key: "sale_invoices", label: "Sale invoiced by", readOnly: true, show: invoiced },
      ]}
      actions={[
        { label: "Put into service", path: "place-in-service", permission: "accounting.post_journalentry", primary: true,
          when: draft, done: "In service", fields: [{ key: "on_date", label: "From", kind: "date" }] },
        { label: "Charge depreciation", path: "depreciate", permission: "accounting.post_journalentry",
          when: inService, done: "Depreciation posted", fields: [{ key: "through", label: "Through", kind: "date" }] },
        { label: "Dispose of it", path: "dispose", permission: "assets.dispose_fixedasset", danger: true,
          when: inService, done: "Disposed of", fields: [
            { key: "on_date", label: "On", kind: "date" },
            { key: "proceeds", label: "Sold for", kind: "money", hint: "Nothing, if scrapped. The gain or loss is booked now" },
            { key: "buyer", label: "Sold to", kind: "pick", pick: PARTY,
              hint: "Who owes it until their sale invoice, raised with the category's proceeds account on its line" },
            { key: "paid_into", label: "Or paid into", kind: "pick", pick: MONEY_ACCOUNT,
              hint: "The bank or cash account, when the money is in hand and no invoice is raised" },
            { key: "memo", label: "Why", wide: true },
          ] },
        { label: "Reinstate it", path: "reinstate", permission: "assets.dispose_fixedasset", danger: true,
          when: disposed, done: "Reinstated: back on the books as though it never went", fields: [
            { key: "on_date", label: "On", kind: "date", hint: "Used only where the disposal's month has closed" },
            { key: "memo", label: "Why", wide: true },
          ] },
        { label: "Split off a component", path: "split-off", permission: "assets.change_fixedasset",
          when: (row) => draft(row) && machine(row), done: "Component split off", then: (part) => `/accounts/assets/${String(part.id)}`,
          fields: [
            { key: "name", label: "Part", wide: true },
            { key: "cost", label: "Its cost", kind: "money", hint: "Taken off this asset's cost" },
            { key: "life_months", label: "Its life (months)", kind: "integer" },
            { key: "salvage_value", label: "Its residual", kind: "money", hint: "Its share of this asset's residual by cost, if left empty" },
          ] },
        // Asked as the server asks it (FixedAsset.uncapitalise): a draft that posted its capitalisation, and not a part
        // split off its machine, which stands on the machine's entry and is undone with it. Offered on a part, or on an
        // asset in service, it answered with the server's 400 (O905).
        { label: "Undo the capitalisation", path: "uncapitalise", permission: "accounting.post_journalentry", danger: true,
          when: (row) => draft(row) && capitalised(row) && !row.split_off, done: "Uncapitalised",
          fields: [{ key: "on_date", label: "On", kind: "date" }] },
      ]}
      panels={[{
        title: "Depreciation charged", permission: "assets.view_depreciationentry", endpoint: "/api/assets/depreciation/",
        query: (asset) => ({ asset: String(asset.id) }),
        columns: [
          { key: "period_end", label: "Month to", kind: "date", width: "9rem" },
          { key: "kind", label: "Charge for", width: "9rem", render: (row) => (row.kind === "extra_shift" ? "Extra shift" : "The month") },
          { key: "amount", label: "Charge", kind: "money", width: "10rem" },
          { key: "reversal", label: "", render: (row) => (row.reversal ? "Reversed" : row.to_disposal ? "To the day before its sale" : "") },
        ],
      }, {
        title: "Components", permission: "assets.view_fixedasset", endpoint: "/api/assets/assets/",
        query: (asset) => ({ parent: String(asset.id) }),
        href: (row) => `/accounts/assets/${String(row.id)}`,
        // Split off by mistake, a part still a draft goes back into its machine: done from here, where the machine
        // stays on the page; from the part's own page, the page would be left showing a part that no longer is.
        rowAction: { label: "Rejoin", permission: "assets.change_fixedasset", when: draft, done: "Rejoined",
          url: (row) => `/api/assets/assets/${String(row.id)}/rejoin/` },
        columns: [
          { key: "number", label: "Number", width: "9rem", render: (row) => String(row.number || "Draft") },
          { key: "name", label: "Part" },
          { key: "cost", label: "Cost", kind: "money", width: "9rem" },
          { key: "life_months", label: "Months", width: "6rem" },
          { key: "net_book_value", label: "Book value", kind: "money", width: "9rem" },
          { key: "status", label: "State", kind: "status", width: "8rem" },
        ],
      }, {
        title: "Shift working", permission: "assets.view_shiftworking", endpoint: "/api/assets/shift-workings/",
        query: (asset) => ({ asset: String(asset.id) }),
        columns: [
          { key: "from_date", label: "From", kind: "date", width: "9rem" },
          { key: "to_date", label: "To", kind: "date", width: "9rem" },
          { key: "shifts", label: "Shifts", width: "8rem", render: (row) => (row.shifts === 3 ? "Triple" : "Double") },
          { key: "days", label: "Days", width: "5rem" },
          { key: "note", label: "From the record" },
        ],
        adder: { label: "Add days worked in shifts", permission: "assets.add_shiftworking", when: (row) => inService(row) && machine(row),
          url: () => "/api/assets/shift-workings/",
          fields: [
            { key: "from_date", label: "From", kind: "date" },
            { key: "to_date", label: "To", kind: "date", hint: "Both days counted; a span may cross a month end" },
            { key: "shifts", label: "Worked", kind: "choice", choices: [["2", "Double shift (+50%)"], ["3", "Triple shift (+100%)"]], initial: "2" },
            { key: "note", label: "From the record", wide: true, hint: "The shift register it comes from" },
          ],
          body: (values, asset) => ({ ...values, asset: asset.id }) },
        remover: { permission: "assets.delete_shiftworking", url: (row) => `/api/assets/shift-workings/${row.id}/` },
      }]}
    />
  );
}
