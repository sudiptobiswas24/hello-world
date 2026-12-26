import { RecordScreen } from "../../views/RecordScreen";

/** How long export proceeds may take to come home, for goods shipped from a day; each export reads the one in force. */
export default function RealisationPeriodForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/realisation-periods/"
      back="/sales/realisation-periods"
      backLabel="FEMA realisation periods"
      newTitle="New realisation period"
      heading={(row) => `${String(row.months)} months from ${String(row.shipped_from)}`}
      permissions={{ add: "sales.add_realisationperiod", change: "sales.change_realisationperiod" }}
      fields={[
        { key: "shipped_from", label: "Goods shipped from", kind: "date" },
        { key: "months", label: "Months to realise", kind: "integer" },
        { key: "citation", label: "Source", kind: "textarea", wide: true, hint: "The regulation or circular it comes from" },
        { key: "confirmed", label: "Confirmed by the tax adviser", kind: "bool" },
      ]}
    />
  );
}
