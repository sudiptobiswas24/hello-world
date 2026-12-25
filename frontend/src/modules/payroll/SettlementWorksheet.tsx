import { date } from "../../lib/format";
import { ReportView, type ParamDef } from "../../views/ReportView";
import { NOTICE_BY, REASONS } from "./SettlementForm";
import { advanceSaid, counted, daysSaid } from "./words";

type Row = { id: string; label: string; amount: string };
type Figures = Record<string, unknown> & {
  recoveries: { advance: number; kind: string; given: string; recover_from: string; amount: string }[];
};

const PARAMS: ParamDef[] = [
  { key: "employee", label: "Leaver", kind: "ref", required: true,
    ref: { endpoint: "/api/hr/employees/", permission: "hr.view_employee", label: (row) => `${String(row.employee_number)} · ${String(row.name)}`, value: (row) => String(row.id) } },
  { key: "reason", label: "Why", kind: "choice", required: true, initial: "resignation", choices: REASONS },
  // Always sent: "All" beside "None" both sent nothing, which the server reads as no notice (hr12).
  { key: "notice_required_days", label: "Notice, days", kind: "choice", initial: "0", required: true,
    choices: [["0", "None"], ["7", "7"], ["15", "15"], ["30", "30"], ["60", "60"], ["90", "90"]] },
  { key: "notice_given_on", label: "Given on", kind: "date" },
  { key: "notice_by", label: "By", kind: "choice", initial: "", choices: NOTICE_BY },
];

const LINES: [string, string][] = [
  ["wages", "A month's wages (basic and DA)"], ["leave_encashment", "Leave encashed"], ["leave_exempt", "of which exempt from tax"],
  ["notice_pay", "Notice pay"], ["notice_owed", "Notice short, owed by them"], ["notice_recovery", "Notice short, recovered"],
  ["gratuity", "Gratuity"], ["bonus", "Bonus"], ["bonus_accrued", "Bonus accrued"], ["taxable", "Taxable"],
  ["tds", "Income tax deducted"], ["net", "Net to pay"], ["last_salary", "Last salary, paid by its run"],
];

/** What a leaver's settlement would pay and take, worked out without posting (L34). */
export default function SettlementWorksheet() {
  return (
    <ReportView<Figures, Row>
      title="Settlement worksheet"
      endpoint="/api/hr/final-settlements/preview/"
      params={PARAMS}
      rows={(data) => [
        ...LINES.map(([key, label]) => ({ id: key, label, amount: String(data[key] ?? "") })),
        // Said once, its date in the app's form: it read "..., recovered from 01-12-2026: recovered" (hr12).
        ...data.recoveries.map((row) => ({ id: `advance-${row.advance}`, label: `${advanceSaid(row)}, recovered`, amount: row.amount })),
      ]}
      above={(data) => (
        <p>Left {date(data.left_on as string)}; due by {date(data.due_on as string)}. Leave {daysSaid(data.leave_days as string)};
          notice served {daysSaid(String(data.notice_served_days ?? 0))}, short {daysSaid(String(data.notice_short_days ?? 0))};
          {" "}gratuity for {counted(Number(data.gratuity_years ?? 0), "year")}.</p>
      )}
      columns={[
        { key: "label", label: "" },
        { key: "amount", label: "Amount", kind: "money", width: "10rem" },
      ]}
      empty="Choose a leaver."
    />
  );
}
