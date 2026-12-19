import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "employee_name", label: "Employee" },
  { key: "year_start", label: "Tax year from", kind: "date", width: "9rem" },
  { key: "regime", label: "Regime", width: "6rem" },
  { key: "previous_salary", label: "Previous employer's salary", kind: "money", width: "11rem" },
  { key: "brought_salary", label: "Brought from the old payroll", kind: "money", width: "11rem" },
];

/** What each person's income tax on salary rests on beyond this payroll, a tax year's (O716). */
export default function EmployeeTaxYears() {
  return (
    <ListView<Row>
      title="Tax years"
      noun={["tax year", "tax years"]}
      endpoint="/api/hr/employee-tax-years/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/tax-years/${row.id}`}
      create={{ href: "/payroll/tax-years/new", permission: "hr.add_employeetaxyear" }}
    />
  );
}
