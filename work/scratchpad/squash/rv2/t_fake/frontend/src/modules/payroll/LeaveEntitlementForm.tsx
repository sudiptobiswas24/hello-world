import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };
const POLICY: FieldDef["ref"] = { endpoint: "/api/hr/leave-policies/", permission: "hr.view_leavepolicy", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/** One person's allowance for a year where it differs from the policy, and what carried into it (O719). */
export default function LeaveEntitlementForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/leave-entitlements/"
      back="/payroll/leave-entitlements"
      backLabel="Leave allowances"
      newTitle="New leave allowance"
      heading={(row) => `${String(row.employee_name ?? "")} · ${String(row.policy_code ?? "")} ${String(row.year ?? "")}`}
      permissions={{ add: "hr.add_leaveentitlement", change: "hr.change_leaveentitlement", delete: "hr.delete_leaveentitlement" }}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true },
        { key: "policy", label: "Policy", kind: "ref", ref: POLICY, createOnly: true },
        { key: "year", label: "Year", kind: "integer", createOnly: true },
        { key: "days", label: "Days", kind: "decimal", places: 2, hint: "Blank: the policy's days" },
        { key: "carried_over", label: "Carried in", kind: "decimal", places: 2, initial: "0", hint: "A closed year's carry is the close's; reopen that year to change it" },
        { key: "note", label: "Note", wide: true },
      ]}
    />
  );
}
