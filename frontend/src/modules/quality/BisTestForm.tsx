import { RecordScreen } from "../../views/RecordScreen";
import { BIS_FREQUENCIES, BIS_LICENCE, CHARACTERISTIC, COUNTED_ITEM } from "./refs";

/**
 * One row of a licence's scheme of testing (L29). Edited or deleted freely: each marking keeps what it was checked
 * against. Retired rather than deleted keeps it on the licence's page.
 */
export default function BisTestForm() {
  return (
    <RecordScreen
      endpoint="/api/quality/bis-tests/"
      back="/quality/bis-licences"
      backLabel="BIS licences"
      newTitle="New test in a scheme"
      heading={(row) => `${String(row.licence_number)} · ${String(row.characteristic_code)}`}
      permissions={{ add: "quality.add_bistest", change: "quality.change_bistest", delete: "quality.delete_bistest" }}
      fields={[
        { key: "licence", label: "Licence", kind: "ref", ref: BIS_LICENCE, createOnly: true, show: (row) => String(row.licence_number) },
        { key: "characteristic", label: "Test", kind: "ref", ref: CHARACTERISTIC },
        { key: "item", label: "Product", kind: "ref", ref: COUNTED_ITEM, hint: "Blank for every product of the licence",
          show: (row) => String(row.item_sku || "Every product") },
        { key: "clause", label: "Clause of the standard" },
        { key: "frequency", label: "How often", kind: "choice", choices: BIS_FREQUENCIES },
        { key: "every", label: "Every (bags or days)", kind: "integer", hint: "Blank for every lot" },
        { key: "before_marking", label: "Must pass before marking", kind: "bool", initial: true },
        { key: "is_active", label: "In the scheme", kind: "bool", initial: true },
        { key: "notes", label: "Notes" },
      ]}
    />
  );
}
