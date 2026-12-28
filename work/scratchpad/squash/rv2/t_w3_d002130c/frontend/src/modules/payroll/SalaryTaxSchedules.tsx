import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const REGIMES: Record<string, string> = { new: "New regime", old: "Old regime" };

const columns: Column<Row>[] = [
  { key: "regime", label: "Regime", width: "9rem", render: (row) => REGIMES[String(row.regime)] ?? String(row.regime) },
  { key: "effective_from", label: "Tax year from", kind: "date", width: "9rem" },
  { key: "standard_deduction", label: "Standard deduction", kind: "money", width: "10rem" },
  { key: "rebate_income_limit", label: "Rebate up to income", kind: "money", width: "10rem" },
  { key: "source", label: "Source" },
  { key: "confirmed_on", label: "Confirmed", kind: "date", width: "8rem" },
];

/** Each regime's income-tax schedule for salary, a tax year's: the slabs, surcharge, standard deduction, rebate and cess (O716). */
export default function SalaryTaxSchedules() {
  return (
    <ListView<Row>
      title="Salary tax"
      noun={["salary tax schedule", "salary tax schedules"]}
      endpoint="/api/hr/salary-tax-schedules/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/salary-tax/${row.id}`}
      create={{ href: "/payroll/salary-tax/new", permission: "hr.add_salarytaxschedule" }}
    />
  );
}
