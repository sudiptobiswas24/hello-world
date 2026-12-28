import { RecordScreen } from "../../views/RecordScreen";
import { SCHEME, SCHEMES } from "./incentiveRefs";

/**
 * One rate: RoDTEP or drawback on a tariff line, as a share of FOB with any cap a unit, from the day it applies.
 * Once an incentive was booked at it, it stands: a new rate is a new row from its own day.
 */
export default function IncentiveRateForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/incentive-rates/"
      back="/sales/incentive-rates"
      backLabel="Export incentive rates"
      newTitle="New export incentive rate"
      heading={(row) => `${SCHEME[String(row.scheme)] ?? ""} ${String(row.tariff_code)} from ${String(row.valid_from)}`}
      permissions={{ add: "sales.add_incentiverate", change: "sales.change_incentiverate", delete: "sales.delete_incentiverate" }}
      fields={[
        { key: "scheme", label: "Scheme", kind: "choice", choices: SCHEMES, initial: "rodtep" },
        { key: "tariff_code", label: "Tariff line", hint: "The eight ITC-HS digits, 63053300 or 6305.33.00" },
        { key: "valid_from", label: "Applies from", kind: "date" },
        { key: "rate_percent", label: "% of FOB", kind: "decimal", places: 3 },
        { key: "cap_per_unit", label: "Capped at (rupees a unit)", kind: "decimal", places: 4, hint: "Blank where the line has no cap" },
        { key: "cap_unit", label: "Cap per", hint: "kg, pieces: the unit the schedule caps" },
        { key: "citation", label: "Source", kind: "textarea", wide: true, hint: "The notification and its schedule" },
        { key: "confirmed", label: "Confirmed by the tax adviser", kind: "bool" },
      ]}
    />
  );
}
