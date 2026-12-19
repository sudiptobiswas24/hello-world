import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const EMPLOYEE: FieldDef["pick"] = { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row: Row) => `${String(row.employee_number)} · ${String(row.name)}` };
const REGIMES: [string, string][] = [["new", "New regime (the default)"], ["old", "Old regime, chosen by the employee"]];

/** A person's tax year beyond this payroll: the regime chosen once a year, a previous employer, the old payroll's year to date (O716). */
export default function EmployeeTaxYearForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/employee-tax-years/"
      back="/payroll/tax-years"
      backLabel="Tax years"
      newTitle="New tax year"
      heading={(row) => `${String(row.employee_name ?? "")}, tax year from ${String(row.year_start ?? "")}`}
      permissions={{ add: "hr.add_employeetaxyear", change: "hr.change_employeetaxyear", delete: "hr.delete_employeetaxyear" }}
      fields={[
        { key: "employee", label: "Employee", kind: "pick", pick: EMPLOYEE, createOnly: true, show: (row) => String(row.employee_name ?? "") },
        { key: "year_start", label: "Tax year from", kind: "date", hint: "1 April" },
        { key: "regime", label: "Regime", kind: "choice", choices: REGIMES, initial: "new", hint: "Chosen once a year: fixed once a slip of the year is posted" },
        { key: "previous_salary", label: "Previous employer's salary", kind: "money", initial: "0", hint: "In the year, from their Form 12B" },
        { key: "previous_tax", label: "Tax that employer deducted", kind: "money", initial: "0" },
        { key: "brought_salary", label: "Salary the old payroll paid", kind: "money", initial: "0", hint: "In the year before the books opened" },
        { key: "brought_tax", label: "Tax the old payroll deducted", kind: "money", initial: "0" },
        { key: "deductions", label: "Deductions verified", kind: "money", initial: "0", hint: "Old regime only: the year's, professional tax among them" },
        { key: "note", label: "Note" },
      ]}
    />
  );
}
