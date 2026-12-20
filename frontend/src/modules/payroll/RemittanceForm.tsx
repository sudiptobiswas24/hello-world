import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const PAYMENT: FieldDef["pick"] = {
  endpoint: "/api/accounting/payments/", permission: "accounting.view_payment", query: { direction: "disbursement", posted: "true" },
  label: (row: Row) => `${String(row.number)} · ${String(row.party_name ?? "")}`,
};
const ACCOUNT: FieldDef["pick"] = {
  endpoint: "/api/accounting/accounts/", permission: "accounting.view_account", label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
};

/**
 * A payment out to PF, ESI or the tax office, said to settle one month of
 * one liability. Recorded, not edited, and not deleted while its payment
 * stands: a payment that did not go through is voided, and its remittance
 * can then go.
 */
export default function RemittanceForm() {
  return (
    <RecordScreen
      endpoint="/api/hr/statutory-remittances/"
      back="/payroll/remittances"
      backLabel="Statutory remittances"
      newTitle="New remittance"
      heading={(row) => `${String(row.account_name ?? "")} · ${String(row.period ?? "")}`}
      permissions={{ add: "hr.add_statutoryremittance", delete: "hr.delete_statutoryremittance" }}
      fields={[
        { key: "payment", label: "Paid by", kind: "pick", pick: PAYMENT, createOnly: true, show: (row) => String(row.payment_number ?? "") },
        { key: "liability_account", label: "Owed into", kind: "pick", pick: ACCOUNT, createOnly: true, show: (row) => String(row.account_name ?? "") },
        { key: "period", label: "For the month of", kind: "date", createOnly: true, hint: "Any day of the month it settles" },
        { key: "amount", label: "Amount", kind: "money", createOnly: true },
        // The challan as the bank's counterfoil gives it: asked of tax on salary, which the quarter's statement quotes (O717).
        { key: "bsr_code", label: "BSR code", createOnly: true, hint: "Seven digits, from the bank's counterfoil" },
        { key: "challan_serial", label: "Challan serial", createOnly: true },
        { key: "challan_date", label: "Challan date", kind: "date", createOnly: true, hint: "The day the bank received it" },
      ]}
    />
  );
}
