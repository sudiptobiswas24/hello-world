import { RecordScreen } from "../../views/RecordScreen";

export default function StatutoryFigureForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/statutory-figures/"
      back="/payroll/statutory-figures"
      backLabel="Statutory figures"
      newTitle="New statutory figure"
      heading={(row) => `${String(row.kind ?? "")} from ${String(row.effective_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "hr.add_statutoryfigure", change: "hr.change_statutoryfigure", delete: "hr.delete_statutoryfigure" }}
      // Offered only where the server would take it, and why not where it would not: a run was paid at it (O567).
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "kind", label: "Figure", kind: "choice", choices: [
          ["epf_ceiling", "EPF wage ceiling"], ["eps_ceiling", "EPS wage ceiling"], ["overtime_multiplier", "Overtime multiple"],
          ["esi_employee_rate", "ESI, employee's share %"], ["esi_employer_rate", "ESI, employer's share %"], ["esi_ceiling", "ESI coverage ceiling"],
          ["bonus_minimum_percent", "Bonus, least %"], ["bonus_maximum_percent", "Bonus, most %"], ["bonus_floor", "Bonus calculation floor"],
          ["bonus_eligibility", "Bonus eligibility ceiling"], ["gratuity_ceiling", "Gratuity ceiling"],
          ["pf_admin_rate", "EPF administration charge %"], ["pf_admin_minimum", "EPF administration charge, least a month"],
          ["edli_rate", "EDLI, employer's %"],
        ] },
        { key: "state", label: "State", hint: "Blank applies in every state" },
        { key: "effective_from", label: "Applies from", kind: "date" },
        { key: "value", label: "Value", kind: "decimal" },
        { key: "source", label: "Source", hint: "The notification, or who confirmed it" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        // The figures the Controller read, so a row changed since is refused, not confirmed unseen.
        { label: "Confirm", path: "confirm", body: (_values, record) => ({ kind: record.kind, state: record.state,
            effective_from: record.effective_from, value: record.value }), permission: "hr.confirm_statutoryfigure",
          when: (row) => !row.confirmed_on, done: "Confirmed: runs are paid at it from its day" },
      ]}
    />
  );
}
