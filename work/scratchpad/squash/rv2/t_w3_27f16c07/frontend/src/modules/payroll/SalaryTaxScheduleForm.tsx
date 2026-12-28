import { RecordScreen } from "../../views/RecordScreen";

const REGIMES: [string, string][] = [["new", "New regime (the default)"], ["old", "Old regime, chosen by the employee"]];

/** One regime's income-tax schedule for salary from a tax year's 1 April. A changed figure waits for the Controller again. */
export default function SalaryTaxScheduleForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/salary-tax-schedules/"
      back="/payroll/salary-tax"
      backLabel="Salary tax"
      newTitle="New salary tax schedule"
      heading={(row) => `Salary tax, ${row.regime === "old" ? "old" : "new"} regime, from ${String(row.effective_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "hr.add_salarytaxschedule", change: "hr.change_salarytaxschedule", delete: "hr.delete_salarytaxschedule" }}
      // Offered only where the server would take it, and why not where it would not: a run was paid at it (O567).
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "regime", label: "Regime", kind: "choice", choices: REGIMES, initial: "new" },
        { key: "effective_from", label: "Tax year from", kind: "date", hint: "1 April" },
        { key: "slabs", label: "Slabs", kind: "textarea", hint: "One band a line: the income above which it applies, and its per cent, from 0 0" },
        { key: "surcharge", label: "Surcharge", kind: "textarea", hint: "The same way, from the first income it applies above: 5000000 10" },
        { key: "standard_deduction", label: "Standard deduction", kind: "money" },
        { key: "rebate_income_limit", label: "Rebate up to an income of", kind: "money" },
        { key: "rebate_max", label: "Rebate, at most", kind: "money" },
        { key: "rebate_marginal_relief", label: "Relief just above the rebate's limit", kind: "bool",
          hint: "The tax is at most the income over the limit: the new regime" },
        { key: "cess_percent", label: "Cess, per cent", kind: "decimal", places: 2 },
        { key: "no_pan_percent", label: "Without a PAN, at least per cent", kind: "decimal", places: 2, initial: "20" },
        { key: "source", label: "Source", hint: "The Finance Act, or who confirmed it" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        { label: "Confirm", path: "confirm", body: (_values, record) => ({ regime: record.regime, effective_from: record.effective_from,
            slabs: record.slabs, surcharge: record.surcharge, standard_deduction: record.standard_deduction,
            rebate_income_limit: record.rebate_income_limit, rebate_max: record.rebate_max,
            rebate_marginal_relief: record.rebate_marginal_relief, cess_percent: record.cess_percent,
            no_pan_percent: record.no_pan_percent }),
          permission: "hr.confirm_salarytaxschedule", when: (row) => !row.confirmed_on,
          done: "Confirmed: income tax on salary is worked out on it for its tax year" },
      ]}
    />
  );
}
