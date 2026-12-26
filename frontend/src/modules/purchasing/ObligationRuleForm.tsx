import { RecordScreen } from "../../views/RecordScreen";
import { LICENCE_KIND, LICENCE_KINDS } from "./licenceRefs";

/** One rule: a kind of licence issued from a day exports within so many months (EPCG: a multiple, and a first block). */
export default function ObligationRuleForm() {
  return (
    <RecordScreen
      endpoint="/api/purchasing/obligation-rules/"
      back="/purchasing/obligation-rules"
      backLabel="Export obligation rules"
      newTitle="New export obligation rule"
      heading={(row) => `${LICENCE_KIND[String(row.kind)] ?? ""} from ${String(row.valid_from)}`}
      permissions={{ add: "purchasing.add_obligationrule", change: "purchasing.change_obligationrule",
        delete: "purchasing.delete_obligationrule" }}
      fields={[
        { key: "kind", label: "Kind", kind: "choice", choices: LICENCE_KINDS, initial: "advance" },
        { key: "valid_from", label: "Licences issued from", kind: "date" },
        { key: "months", label: "Months to export", kind: "integer" },
        { key: "multiple", label: "Times the duty saved", kind: "decimal", places: 2, hint: "EPCG" },
        { key: "first_block_months", label: "First block, months", kind: "integer", hint: "EPCG" },
        { key: "first_block_percent", label: "First block, % of the obligation", kind: "decimal", places: 2, hint: "EPCG" },
        { key: "citation", label: "Source", kind: "textarea", wide: true, hint: "The policy paragraph it comes from" },
        { key: "confirmed", label: "Confirmed by the DGFT consultant", kind: "bool" },
      ]}
    />
  );
}
