import { RecordScreen } from "../../views/RecordScreen";

export const LEAVE_TYPES: [string, string][] = [
  ["vacation", "Vacation"], ["sick", "Sick"], ["unpaid", "Unpaid"], ["other", "Other"],
  ["maternity", "Maternity"], ["esi", "ESI benefit"], ["half_pay", "Half pay"], ["comp_off", "Comp-off"],
];

/** A kind of leave and how many days of it a year brings: made and changed here (O719), as in the admin. */
export default function LeavePolicyForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/leave-policies/"
      back="/payroll/leave-policies"
      backLabel="Leave policies"
      newTitle="New leave policy"
      heading={(row) => String(row.code ?? "") + " · " + String(row.name ?? "")}
      state={(row) => (row.is_active === false ? { label: "Inactive", tone: "draft" } : null)}
      permissions={{ add: "hr.add_leavepolicy", change: "hr.change_leavepolicy", delete: "hr.delete_leavepolicy" }}
      fields={[
        { key: "code", label: "Code" },
        { key: "name", label: "Name" },
        { key: "leave_type", label: "Leave type", kind: "choice", choices: LEAVE_TYPES, initial: "vacation", hint: "Half pay pays half of each day; ESI benefit is paid by ESIC, so its policy pays nothing" },
        { key: "annual_days", label: "Annual days", kind: "decimal", places: 2, initial: "0", hint: "Working days a full year grants. A change applies from next January: this year keeps the days it had" },
        { key: "accrues_monthly", label: "Earned a twelfth a month", kind: "bool", initial: false },
        { key: "carry_over_limit", label: "Carries at most", kind: "decimal", places: 2, initial: "0", hint: "Days a year's end carries into the next; the rest lapses" },
        { key: "allows_negative", label: "May go overdrawn", kind: "bool", initial: false },
        { key: "is_paid", label: "Paid", kind: "bool", initial: true },
        { key: "sandwich", label: "Sandwich rule", kind: "bool", initial: false, hint: "Weekly offs and holidays between days of this leave count as leave" },
        { key: "is_active", label: "Active", kind: "bool", initial: true },
      ]}
    />
  );
}
