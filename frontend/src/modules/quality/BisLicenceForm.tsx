import { count, date } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { BIS_FREQUENCIES, CHARACTERISTIC, COUNTED_ITEM } from "./refs";

type Row = Record<string, unknown>;

/**
 * One BIS licence (L29): its products, the days it is valid, the scheme of testing it carries and the lots marked
 * under it. A renewal moves its last day on; neither the days nor the products narrow under a standing marking.
 */
export default function BisLicenceForm() {
  return (
    <RecordScreen
      endpoint="/api/quality/bis-licences/"
      back="/quality/bis-licences"
      backLabel="BIS licences"
      newTitle="New BIS licence"
      heading={(row) => `${String(row.number)} · ${String(row.standard)}`}
      permissions={{ add: "quality.add_bislicence", change: "quality.change_bislicence", delete: "quality.delete_bislicence" }}
      fields={[
        { key: "number", label: "Licence number", hint: "CM/L-..." },
        { key: "standard", label: "Standard", hint: "IS 14968:2015" },
        { key: "product", label: "As the licence words it", wide: true },
        { key: "valid_from", label: "Valid from", kind: "date" },
        { key: "valid_to", label: "Valid to", kind: "date", hint: "A renewal moves this day on" },
        { key: "items", label: "Products", kind: "refs", ref: COUNTED_ITEM, wide: true,
          show: (row) => String(row.item_skus || "None yet") },
        { key: "notes", label: "Notes", kind: "textarea" },
      ]}
      panels={[{
        title: "Scheme of testing", permission: "quality.view_bistest", endpoint: "/api/quality/bis-tests/",
        query: (record) => ({ licence: String(record.id) }),
        href: (row) => `/quality/bis-tests/${String(row.id)}`,
        columns: [
          { key: "characteristic_code", label: "Test", render: (row: Row) => `${String(row.characteristic_code)} · ${String(row.characteristic_name)}` },
          { key: "clause", label: "Clause", width: "6rem" },
          { key: "item_sku", label: "Product", width: "9rem", render: (row: Row) => String(row.item_sku || "Every product") },
          { key: "frequency_label", label: "How often", width: "12rem",
            render: (row: Row) => (row.frequency === "lot" ? "Every lot" : `Every ${count(row.every as number)} ${String(row.frequency)}`) },
          { key: "before_marking", label: "Before marking", width: "8rem", render: (row: Row) => (row.before_marking ? "Yes" : "No, periodic") },
          { key: "is_active", label: "", width: "6rem", render: (row: Row) => (row.is_active ? "" : "Retired") },
        ],
        adder: {
          label: "Add a test", permission: "quality.add_bistest", url: () => "/api/quality/bis-tests/",
          fields: [
            { key: "characteristic", label: "Test", kind: "ref", ref: CHARACTERISTIC },
            { key: "clause", label: "Clause" },
            { key: "frequency", label: "How often", kind: "choice", choices: BIS_FREQUENCIES, initial: "lot" },
            { key: "every", label: "Every (bags or days)", kind: "integer", hint: "Blank for every lot" },
            { key: "before_marking", label: "Must pass before marking", kind: "bool", initial: true },
          ],
          body: (values, record) => ({ ...values, every: values.every === "" ? null : values.every, licence: record.id }),
        },
      }, {
        title: "Lots marked", permission: "quality.view_isimarking", endpoint: "/api/quality/isi-markings/",
        query: (record) => ({ licence: String(record.id) }),
        href: (row) => `/quality/isi-markings/${String(row.id)}`,
        columns: [
          { key: "marked_on", label: "Marked on", width: "9rem", render: (row: Row) => date(row.marked_on as string) },
          { key: "lot_code", label: "Lot" },
          { key: "bags", label: "Bags", kind: "quantity", width: "8rem", render: (row: Row) => count(row.bags as number) },
          { key: "voided_at", label: "", width: "6rem", render: (row: Row) => (row.voided_at ? "Voided" : "") },
        ],
      }]}
    />
  );
}
