import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { LICENCE_KIND, LICENCE_KINDS, LICENCE_STATUS, UNIT } from "./licenceRefs";

type Row = Record<string, unknown>;

const open = (row: Row) => row.status === "open";

/** A shipping bill filed under this kind of licence, to count against its obligation. */
const billFor = (licence: Row): FieldDef["pick"] => ({
  endpoint: "/api/sales/shipping-bills/", permission: "sales.view_shippingbill",
  query: { filed_under: String(licence.kind) },
  label: (row: Row) => `${String(row.sb_number)} · ${String(row.port_code)} · ${String(row.invoice_number)}`,
  detail: (row: Row) => `${String(row.sb_date)} · ${String(row.fob_inr ?? "")} FOB`,
});

const shown = (value: unknown) => (value === null || value === undefined || value === "" ? "—" : String(value));

/**
 * An Advance Authorisation or EPCG licence. An Advance Authorisation's obligation is its FOB value and quantity,
 * its inputs capped by CIF and quantity; EPCG's is a multiple of the duty its imports saved, half of it within
 * the first block. The bills of entry under it are its imports, the shipping bills filed under it discharge it;
 * met, it is redeemed by DGFT's discharge certificate, and reopened if that is withdrawn.
 */
export default function LicenceForm() {
  return (
    <RecordScreen
      endpoint="/api/purchasing/licences/"
      back="/purchasing/licences"
      backLabel="Export licences"
      newTitle="New export licence"
      heading={(row) => `${LICENCE_KIND[String(row.kind)] ?? ""} ${String(row.number ?? "")}`}
      state={(row) => ({ label: LICENCE_STATUS[String(row.status)] ?? String(row.status), tone: open(row) ? "open" : "done" })}
      permissions={{ add: "purchasing.add_licence", change: "purchasing.change_licence", delete: "purchasing.delete_licence" }}
      editable={open}
      deletable={open}
      fields={[
        { key: "kind", label: "Kind", kind: "choice", choices: LICENCE_KINDS, initial: "advance", createOnly: true },
        { key: "number", label: "Licence number", hint: "Its ten digits" },
        { key: "issued_on", label: "Issued on", kind: "date" },
        { key: "applied_on", label: "Applied for on", kind: "date", hint: "Exports from this day count" },
        { key: "port_code", label: "Port of registration", hint: "Six characters, INCCU1" },
        { key: "imports_until", label: "Imports until", kind: "date" },
        { key: "exempts_igst", label: "Exempts IGST on the imports too", kind: "bool", initial: true },
        { key: "export_product", label: "Product to export" },
        { key: "eo_value", label: "Export obligation, FOB in rupees", kind: "money", hint: "Advance Authorisation" },
        { key: "eo_quantity", label: "Export obligation, quantity", kind: "decimal", places: 3, hint: "Advance Authorisation" },
        { key: "eo_unit", label: "Exported in", kind: "ref", ref: UNIT, show: (row) => shown(row.eo_unit_code) },
        { key: "import_cif", label: "Inputs allowed, CIF in rupees", kind: "money", hint: "Advance Authorisation" },
        { key: "import_quantity", label: "Inputs allowed, quantity", kind: "decimal", places: 3, hint: "Advance Authorisation" },
        { key: "import_unit", label: "Inputs in", kind: "ref", ref: UNIT, show: (row) => shown(row.import_unit_code) },
        { key: "duty_saved_authorised", label: "Duty saved, as licensed", kind: "money", hint: "EPCG: until a bill of entry clears under it" },
        { key: "eo_ends", label: "Export by", kind: "date", hint: "Blank: as the rule in force on the day of issue has it" },
        { key: "extension_reference", label: "Extended by", hint: "The DGFT letter, if the period was extended" },
        { key: "rule_text", label: "Rule", readOnly: true, existingOnly: true, wide: true,
          show: (row) => `${String(row.rule_text)}${row.rule_confirmed ? "" : " (not yet confirmed)"}` },
        { key: "obligation_value", label: "Obligation", kind: "money", readOnly: true, existingOnly: true },
        { key: "discharged_value", label: "Exported against it", kind: "money", readOnly: true, existingOnly: true },
        { key: "value_left", label: "Still to export", kind: "money", readOnly: true, existingOnly: true },
        { key: "discharged_quantity", label: "Quantity exported", readOnly: true, existingOnly: true, show: (row) => shown(row.discharged_quantity) },
        { key: "quantity_left", label: "Quantity still to export", readOnly: true, existingOnly: true, show: (row) => shown(row.quantity_left) },
        { key: "imported_cif", label: "Imported, CIF", kind: "money", readOnly: true, existingOnly: true },
        { key: "imported_quantity", label: "Imported, quantity", readOnly: true, existingOnly: true, show: (row) => shown(row.imported_quantity) },
        { key: "duty_saved", label: "Duty foregone", kind: "money", readOnly: true, existingOnly: true },
        { key: "first_block_ends", label: "First block ends", readOnly: true, existingOnly: true, show: (row) => shown(row.first_block_ends) },
        { key: "first_block_short", label: "First block still to export", readOnly: true, existingOnly: true, show: (row) => shown(row.first_block_short) },
        { key: "value_addition", label: "Value addition %", readOnly: true, existingOnly: true, show: (row) => shown(row.value_addition) },
        { key: "days_left", label: "Days left", readOnly: true, existingOnly: true, show: (row) => shown(row.days_left) },
        { key: "eodc_number", label: "Discharge certificate", readOnly: true, existingOnly: true,
          show: (row) => (row.eodc_number ? `${String(row.eodc_number)} of ${String(row.redeemed_on)}` : "—") },
      ]}
      actions={[
        { label: "Redeem", path: "redeem", permission: "purchasing.redeem_licence", primary: true,
          when: (row) => open(row) && Boolean(row.met),
          fields: [{ key: "eodc_number", label: "EODC number" }, { key: "date", label: "Redeemed on", kind: "date" }],
          done: "Licence redeemed" },
        { label: "Reopen", path: "reopen", permission: "purchasing.redeem_licence", danger: true, when: (row) => !open(row),
          fields: [{ key: "reason", label: "Why", kind: "textarea" }], done: "Licence reopened" },
      ]}
      panels={[
        {
          title: "Exports discharging it", permission: "purchasing.view_licenceexport", endpoint: "/api/purchasing/licence-exports/",
          query: (row) => ({ licence: String(row.id) }), href: (row) => `/sales/exports/${String(row.invoice)}`,
          columns: [
            { key: "sb_number", label: "Shipping bill" }, { key: "sb_date", label: "Shipped", kind: "date" },
            { key: "invoice_number", label: "Invoice" }, { key: "fob_inr", label: "FOB in rupees", kind: "money" },
            { key: "quantity", label: "Quantity", kind: "quantity" },
          ],
          adder: { label: "Add an export", permission: "purchasing.add_licenceexport", url: () => "/api/purchasing/licence-exports/",
            when: open,
            fields: (row) => [
              { key: "shipping_bill", label: "Shipping bill", kind: "pick", pick: billFor(row) },
              { key: "fob_inr", label: "FOB counted", kind: "money", hint: "Blank: all the bill's FOB not counted on another licence" },
              { key: "quantity", label: "Quantity", kind: "decimal", places: 3, hint: "Advance Authorisation: in its export unit" },
            ],
            body: (values, row) => ({ ...values, licence: row.id }) },
          remover: { permission: "purchasing.delete_licenceexport", url: (row) => `/api/purchasing/licence-exports/${String(row.id)}/`, when: open },
        },
        {
          title: "Imports under it", permission: "purchasing.view_billofentry", endpoint: "/api/purchasing/bills-of-entry/",
          query: (row) => ({ licence: String(row.id) }), href: (row) => `/purchasing/bills-of-entry/${String(row.id)}`,
          columns: [
            { key: "number", label: "Entry", render: (row) => String(row.number || "Draft") },
            { key: "be_number", label: "BE" }, { key: "be_date", label: "Date", kind: "date" },
            { key: "status", label: "Status" }, { key: "assessable_total", label: "Assessable", kind: "money" },
            { key: "foregone_total", label: "Duty foregone", kind: "money" },
          ],
        },
      ]}
    />
  );
}
