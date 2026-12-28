import { RecordScreen } from "../../views/RecordScreen";
import { KEPT_ACCOUNT } from "../purchasing/refs";

/** The sections tax is deducted under: each one's threshold and where the tax is owed or claimed. Its rates are dated rows under TDS rates. Kept by the plant; they change with every budget. */
export default function TdsSectionForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/tds-sections/"
      back="/settings/tds-sections"
      backLabel="TDS sections"
      newTitle="New section"
      heading={(row) => String(row.code ?? "") + " · " + String(row.name ?? "")}
      state={(row) => (row.is_active === false ? { label: "Inactive", tone: "draft" } : null)}
      permissions={{ add: "accounting.add_tdssection", change: "accounting.change_tdssection", delete: "accounting.delete_tdssection" }}
      fields={[
        { key: "code", label: "Code", hint: "194Q, 194C, 194J" },
        { key: "name", label: "Name" },
        { key: "section_1961", label: "Section, Income-tax Act 1961", hint: "194C: named on periods before 1 April 2026" },
        { key: "section_2025", label: "Section, Income-tax Act 2025", hint: "393(1): named on periods from 1 April 2026" },
        { key: "mode", label: "Taxed on", kind: "choice", choices: [["excess", "On what the year passes the threshold by (194Q)"], ["whole", "On the whole year once a limit is passed (194C, 194J)"]], initial: "whole" },
        { key: "single_threshold", label: "One bill above", kind: "money", hint: "What a new rate row starts from; a bill is worked at its day's rate row's" },
        { key: "annual_threshold", label: "The year above", kind: "money", hint: "What a new rate row starts from; a bill is worked at its day's rate row's" },
        { key: "payable_account", label: "Payable account", kind: "pick", pick: KEPT_ACCOUNT, hint: "Where tax the company deducts is owed until a challan pays it over" },
        { key: "receivable_account", label: "Receivable account", kind: "pick", pick: KEPT_ACCOUNT, hint: "Where tax a customer deducted waits to be claimed against Form 26AS" },
        { key: "is_active", label: "Active", kind: "bool", initial: true },
      ]}
    />
  );
}
