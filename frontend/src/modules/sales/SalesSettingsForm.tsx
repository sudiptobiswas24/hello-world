import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const ACCOUNT: FieldDef["ref"] = { endpoint: "/api/accounting/accounts/", permission: "accounting.view_account", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };
const CHARGE: FieldDef["ref"] = { endpoint: "/api/accounting/charge-types/", permission: "accounting.view_chargetype", label: (row: Row) => `${String(row.code)} · ${String(row.name)}` };

/** Which charge is freight, and where the sales side's own money lands. Each posting keeps what it read. */
export default function SalesSettingsForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/sales-settings/"
      back="/sales/sales-settings"
      backLabel="Sales settings"
      newTitle="New sales settings"
      heading={() => "Sales settings"}
      permissions={{ change: "sales.change_salessettings" }}
      fields={[
        { key: "freight_charge", label: "Freight charge", kind: "ref", ref: CHARGE, hint: "A line of it is freight: billed only on paid terms, and taxed as the goods it carries" },
        { key: "brokerage_expense_account", label: "Brokerage expense", kind: "ref", ref: ACCOUNT, hint: "Debited with the commission each invoice accrues" },
        { key: "brokerage_accrued_account", label: "Brokerage accrued", kind: "ref", ref: ACCOUNT, hint: "Credited as it accrues, cleared as the broker bills" },
        { key: "broker_payable_account", label: "Brokers payable", kind: "ref", ref: ACCOUNT, hint: "What a broker's bill owes them after the tax deducted" },
        { key: "emd_deposit_account", label: "EMD deposits", kind: "ref", ref: ACCOUNT, hint: "An asset: tender deposits until refunded or forfeited" },
        { key: "emd_forfeit_account", label: "EMD forfeited", kind: "ref", ref: ACCOUNT, hint: "An expense: a deposit the customer kept" },
        { key: "samples_account", label: "Samples", kind: "ref", ref: ACCOUNT, hint: "An expense: what samples sent cost, moved off cost of sales" },
        { key: "export_igst_refund_account", label: "IGST refund receivable", kind: "ref", ref: ACCOUNT, hint: "An asset: IGST paid on exports, claimed back from customs, until refunded" },
        { key: "rodtep_receivable_account", label: "RoDTEP receivable", kind: "ref", ref: ACCOUNT, hint: "An asset: RoDTEP booked on each shipping bill until a scrip credits it" },
        { key: "drawback_receivable_account", label: "Drawback receivable", kind: "ref", ref: ACCOUNT, hint: "An asset: duty drawback booked on each shipping bill until customs pay it" },
        { key: "export_incentive_income_account", label: "Export incentive income", kind: "ref", ref: ACCOUNT, hint: "Income: RoDTEP and drawback as booked; a shortfall written off comes back off it" },
        { key: "rodtep_scrip_account", label: "RoDTEP scrips held", kind: "ref", ref: ACCOUNT, hint: "An asset: the e-scrips' balance until sold, spent on duty or lapsed" },
        { key: "scrip_loss_account", label: "Loss on scrips", kind: "ref", ref: ACCOUNT, hint: "A scrip sold below its face (a premium is credited here), or lapsed" },
      ]}
    />
  );
}
