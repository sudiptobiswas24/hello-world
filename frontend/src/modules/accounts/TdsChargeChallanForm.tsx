import { RecordScreen } from "../../views/RecordScreen";
import { MONEY_ACCOUNT, SECTION } from "./refs";

/**
 * Interest and fees booked under one section, paid over by one challan through the path tax is paid by: the
 * counterfoil's amount, its CIN asked of every live challan. Voided on the challan's own screen.
 */
export default function TdsChargeChallanForm() {
  return (
    <RecordScreen
      endpoint="/api/purchasing/tds-challans/"
      createUrl="/api/gst/tds-charges/pay/"
      back="/accounts/tds-charges"
      backLabel="TDS interest and fees"
      newTitle="Pay TDS interest and fees over"
      heading={(row) => `${String(row.section_code ?? "")} · ${String(row.bsr_code ?? "")}/${String(row.challan_number ?? "")}`}
      afterCreate={(row) => `/accounts/tds-challans/${String(row.id)}`}
      permissions={{ add: "purchasing.add_tdschallan" }}
      fields={[
        { key: "section", label: "Booked under", kind: "ref", ref: SECTION },
        { key: "date", label: "Paid on", kind: "date" },
        { key: "bank_account", label: "From", kind: "pick", pick: MONEY_ACCOUNT },
        { key: "challan_number", label: "Challan number", hint: "Its serial's five digits, as on the counterfoil" },
        { key: "bsr_code", label: "BSR code", hint: "The bank branch's seven digits" },
        { key: "amount", label: "Amount", kind: "money", hint: "As the counterfoil shows it" },
      ]}
    />
  );
}
