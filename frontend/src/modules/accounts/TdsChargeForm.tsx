import { useSearchParams } from "react-router";
import { useGet } from "../../api/hooks";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { RecordScreen } from "../../views/RecordScreen";
import { ACCOUNT, SECTION } from "./refs";
import type { Statement } from "./TdsStatementForm";

const KINDS: [string, string][] = [
  ["late_deposit", "Interest: deposited late (1.5% a month or part)"],
  ["late_deduction", "Interest: deducted late (1% a month or part)"],
  ["late_filing", "Fee: statement filed late (200 a day)"],
];
const DEDUCTION = {
  endpoint: "/api/purchasing/tds-deductions/", permission: "purchasing.view_tdsdeduction",
  query: { reversed_on__isnull: "true" },
  label: (row: Record<string, unknown>) => `${String(row.bill_number)} · ${String(row.vendor_name)} · ${String(row.section_code)} ${String(row.amount)}`,
};
/** A broker's bill, whose 194H is charged interest as a deduction is (sales.brokers). */
const BROKER_BILL = {
  endpoint: "/api/sales/broker-bills/", permission: "sales.view_brokerbill",
  query: { voided_entry__isnull: "true" },
  label: (row: Record<string, unknown>) => `${String(row.number)} · ${String(row.broker_name)} · ${String(row.section_code)} ${String(row.tds_amount)}`,
};

/**
 * One charge booked: what the law charges to the day, less what is booked already. Interest on a deposit is booked
 * once the tax is paid; a fee may be booked before the statement is filed and topped up after. Reversed while no
 * live challan has paid it.
 */
export default function TdsChargeForm() {
  // Opened from the owed report's Book: the charge and the deduction it is on, filled in.
  const [search] = useSearchParams();
  const kind = search.get("kind") ?? undefined;
  const deduction = search.get("deduction") ? Number(search.get("deduction")) : undefined;
  const brokerBill = search.get("broker_bill") ? Number(search.get("broker_bill")) : undefined;
  // A new form's blank is built before any value is chosen: until a charge is picked, the one the link named decides
  // which fields it has, so a fee opened from the owed report comes with its statement and quarter filled in.
  const isFee = (row: Record<string, unknown>) => (row.kind ?? kind) === "late_filing";
  // The statements a fee may be on, from the server, by what each reports: the charge names the form its quarter's
  // law gives (statutory_names on the server), never a number written here (O967).
  const forms = useGet<Statement[]>("/api/gst/tds-charges/forms/");
  if (forms.isError) return <ErrorPanel error={forms.error} retry={() => void forms.refetch()} />;
  if (!forms.data) return <div className="loading">Opening…</div>;
  const statements = forms.data.map((one): [string, string] => [one.form, one.label]);
  return (
    <RecordScreen
      endpoint="/api/gst/tds-charges/"
      createUrl="/api/gst/tds-charges/book/"
      back="/accounts/tds-charges"
      backLabel="TDS interest and fees"
      newTitle="Book TDS interest or fee"
      heading={(row) => `${String(row.kind_label ?? "")} · ${String(row.on ?? "")}`}
      state={(row) => (row.reversed ? { label: "Reversed", tone: "void" }
        : row.challan_label ? { label: "Paid", tone: "done" } : { label: "Booked", tone: "open" })}
      permissions={{ add: "purchasing.add_tdscharge" }}
      fields={(row) => [
        { key: "kind", label: "Charge", kind: "choice", choices: KINDS, initial: kind, show: (record) => String(record.kind_label ?? "") },
        // Interest is on one deduction or one broker's bill: the one the owed report's Book named, or the other left out.
        ...(isFee(row) || brokerBill ? [] : [
          { key: "deduction", label: "Deduction", kind: "ref" as const, ref: DEDUCTION, createOnly: true, initial: deduction,
            hint: "Interest is worked on one deduction" }]),
        ...(isFee(row) || !brokerBill ? [] : [
          { key: "broker_bill", label: "Broker's bill", kind: "ref" as const, ref: BROKER_BILL, createOnly: true,
            initial: brokerBill, hint: "Interest is worked on the 194H deducted on it" }]),
        ...(isFee(row) ? [
          { key: "form", label: "Statement", kind: "choice" as const, choices: statements, createOnly: true,
            initial: search.get("form") ?? undefined },
          { key: "quarter_start", label: "Quarter from", kind: "date" as const, createOnly: true,
            initial: search.get("quarter_start") ?? undefined,
            hint: "1 April, 1 July, 1 October or 1 January" },
          { key: "section", label: "Owed under", kind: "ref" as const, ref: SECTION, createOnly: true,
            hint: "The section whose payable account it is owed into and paid from" }] : []),
        { key: "expense_account", label: "Expense account", kind: "pick", pick: ACCOUNT, createOnly: true },
        { key: "date", label: "Booked on", kind: "date", createOnly: true, hint: "Not before the day it is worked to" },
        { key: "on", label: "On", existingOnly: true, readOnly: true },
        { key: "section_code", label: "Section", existingOnly: true, readOnly: true },
        { key: "worked_from", label: "Worked from", kind: "date", existingOnly: true, readOnly: true },
        { key: "worked_to", label: "Worked to", kind: "date", existingOnly: true, readOnly: true },
        { key: "due_on", label: "Due on", kind: "date", existingOnly: true, readOnly: true },
        { key: "months", label: "Months or part", existingOnly: true, readOnly: true },
        { key: "days", label: "Days", existingOnly: true, readOnly: true },
        { key: "rate", label: "Rate", kind: "decimal", places: 4, existingOnly: true, readOnly: true },
        { key: "base", label: "On", kind: "money", existingOnly: true, readOnly: true },
        { key: "worked", label: "Worked to the day", kind: "money", existingOnly: true, readOnly: true },
        { key: "amount", label: "Booked", kind: "money", existingOnly: true, readOnly: true },
        { key: "challan_label", label: "Paid by", existingOnly: true, readOnly: true },
        { key: "reversed_on", label: "Reversed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        { label: "Reverse", path: "reverse", permission: "purchasing.post_bill", danger: true,
          when: (row) => !row.reversed && !row.challan_label, done: "Reversed: the entry is taken back" },
      ]}
    />
  );
}
