import { RecordScreen } from "../../views/RecordScreen";
import { BROKER } from "./brokerRefs";

type Row = Record<string, unknown>;

/**
 * A broker's bill: everything accrued for them up to its day and not yet billed, in one. Tax is deducted under
 * 194H at the dated rate once the year's commission passes the threshold, and the year's earlier untaxed bills are
 * caught up with it. Voided, never edited: its accruals wait for the next bill.
 */
export default function BrokerBillForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/broker-bills/"
      createUrl="/api/sales/broker-bills/bill/"
      back="/sales/broker-bills"
      backLabel="Broker bills"
      newTitle="Bill a broker"
      heading={(row) => `${String(row.number ?? "")} · ${String(row.broker_name ?? "")}`}
      state={(row) => (row.voided_on ? { label: "Voided", tone: "void" } : { label: "Posted", tone: "done" })}
      permissions={{ add: "sales.add_brokerbill" }}
      editable={() => false}
      fields={[
        { key: "broker", label: "Broker", kind: "pick", pick: BROKER, createOnly: true, show: (row: Row) => String(row.broker_name ?? "") },
        { key: "bill_date", label: "Date", kind: "date", createOnly: true, hint: "Bills what was accrued up to this day" },
        { key: "reference", label: "Their bill", createOnly: true },
        { key: "amount", label: "Commission", kind: "money", readOnly: true, existingOnly: true },
        { key: "section_code", label: "Section", readOnly: true, existingOnly: true },
        { key: "tds_rate", label: "TDS rate %", kind: "decimal", readOnly: true, existingOnly: true },
        { key: "tds_base", label: "Tax worked on", kind: "money", readOnly: true, existingOnly: true,
          hint: "This bill, and the year's earlier untaxed bills it caught up" },
        { key: "tds_amount", label: "TDS", kind: "money", readOnly: true, existingOnly: true },
        { key: "net", label: "Owed to the broker", kind: "money", readOnly: true, existingOnly: true },
        { key: "caught_up_by_number", label: "Tax caught up on", readOnly: true, existingOnly: true,
          show: (row: Row) => String(row.caught_up_by_number || "—") },
        { key: "void_reason", label: "Voided because", readOnly: true, existingOnly: true,
          show: (row: Row) => (row.voided_on ? `${String(row.void_reason)} (${String(row.voided_on)})` : "—") },
      ]}
      actions={[
        { label: "Void", path: "void", permission: "sales.change_brokerbill", danger: true,
          when: (row) => !row.voided_on, done: (row) => `${String(row.number)} voided`,
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "on_date", label: "Voided on", kind: "date" }] },
      ]}
      panels={[{
        title: "Commission billed", permission: "sales.view_brokercommission", endpoint: "/api/sales/broker-commissions/",
        query: (row) => ({ broker_bill: String(row.id) }), href: (row) => `/sales/invoices/${String(row.invoice)}`,
        columns: [
          { key: "invoice_number", label: "Invoice" }, { key: "date", label: "Date", kind: "date" },
          { key: "value", label: "Goods' value", kind: "money" }, { key: "amount", label: "Commission", kind: "money" },
        ],
      }]}
    />
  );
}
