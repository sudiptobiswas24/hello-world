import { ListView, type Column } from "../../views/ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "run_number", label: "Run", width: "10rem", render: (row) => String(row.run_number || row.run_name || "") },
  { key: "period_end", label: "Month to", kind: "date", width: "8rem" },
  { key: "employee", label: "No.", width: "6rem" },
  { key: "name", label: "Name" },
  { key: "gross", label: "Gross", kind: "money", width: "9rem" },
  { key: "deductions", label: "Deductions", kind: "money", width: "9rem" },
  { key: "net", label: "Net", kind: "money", width: "9rem" },
];

/** Every pay run's slips, each opening on its lines: reached from a run's own page. */
export default function Payslips() {
  return (
    <ListView<Row>
      title="Payslips"
      noun={["payslip", "payslips"]}
      endpoint="/api/hr/payslips/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/payroll/payslips/${row.id}`}
    />
  );
}
