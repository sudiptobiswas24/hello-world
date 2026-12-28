import { aboveZero } from "../../lib/decimal";
import { RecordScreen } from "../../views/RecordScreen";
import { MONEY_IN } from "./exportRefs";
import { RODTEP_DUE, SCRIP_STATUS, SCRIP_TONES, USE_KIND } from "./incentiveRefs";

type Row = Record<string, unknown>;

const draft = (row: Row) => row.status === "draft";
const credited = (row: Row) => row.status === "credited";
const left = (row: Row) => credited(row) && aboveZero(String(row.balance ?? "0"));

/**
 * A RoDTEP e-scrip: the shipping bills it credits, each for what customs sanctioned. Credited, the scrips held are
 * debited and each bill's receivable cleared; what is left on it is sold for money (the difference to its face
 * booked as a loss or a premium), spent on basic customs duty from the bill of entry, or lapses after its last day.
 * Each use booked wrong is reversed; the scrip is voided while none stands.
 */
export default function RodtepScripForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/rodtep-scrips/"
      back="/sales/rodtep-scrips"
      backLabel="RoDTEP scrips"
      newTitle="New RoDTEP scrip"
      heading={(row) => `Scrip ${String(row.scrip_number ?? "")}`}
      state={(row) => ({ label: SCRIP_STATUS[String(row.status)] ?? String(row.status), tone: SCRIP_TONES[String(row.status)] ?? "draft" })}
      permissions={{ add: "sales.add_incentivescrip", change: "sales.change_incentivescrip", delete: "sales.delete_incentivescrip" }}
      editable={draft}
      deletable={draft}
      fields={[
        { key: "scrip_number", label: "Scrip number", hint: "As the ICEGATE ledger shows it" },
        { key: "scrip_date", label: "Made on", kind: "date" },
        { key: "expires_on", label: "Expires on", kind: "date", hint: "Its last day of use" },
        { key: "face", label: "Face", kind: "money", readOnly: true, existingOnly: true },
        { key: "used", label: "Sold or used", kind: "money", readOnly: true, existingOnly: true },
        { key: "balance", label: "Left on it", kind: "money", readOnly: true, existingOnly: true },
        { key: "account_name", label: "Held in", readOnly: true, existingOnly: true, show: (row) => String(row.account_name || "—") },
        { key: "void_reason", label: "Voided because", readOnly: true, existingOnly: true,
          show: (row) => (row.voided_on ? `${String(row.void_reason)} (${String(row.voided_on)})` : "—") },
      ]}
      actions={[
        { label: "Credit", path: "credit", permission: "sales.credit_incentivescrip", primary: true,
          when: (row) => draft(row) && aboveZero(String(row.face ?? "0")), done: "Scrip credited" },
        { label: "Lapse", path: "lapse", permission: "sales.add_scripuse", url: () => "/api/sales/scrip-uses/lapse/",
          when: left, fields: [{ key: "date", label: "Lapsed on", kind: "date", hint: "After its last day" }],
          body: (values, row) => ({ scrip: row.id, date: values.date || null }), done: "What was left lapsed" },
        { label: "Void", path: "void", permission: "sales.credit_incentivescrip", danger: true, when: (row) => row.status !== "void",
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "date", label: "Voided on", kind: "date" }],
          done: "Scrip voided" },
      ]}
      panels={[
        {
          title: "Shipping bills it credits", permission: "sales.view_scripline", endpoint: "/api/sales/scrip-lines/",
          query: (row) => ({ scrip: String(row.id) }), href: (line) => `/sales/export-incentives/${String(line.incentive)}`,
          columns: [
            { key: "sb_number", label: "Shipping bill" }, { key: "sb_date", label: "Shipped", kind: "date" },
            { key: "invoice_number", label: "Invoice" }, { key: "booked", label: "Booked", kind: "money" },
            { key: "amount", label: "Credited", kind: "money" },
          ],
          adder: { label: "Add a shipping bill", permission: "sales.add_scripline", url: () => "/api/sales/scrip-lines/",
            when: draft,
            fields: [
              { key: "incentive", label: "RoDTEP on", kind: "pick", pick: RODTEP_DUE },
              { key: "amount", label: "Credited", kind: "money", hint: "Blank: all that is outstanding on it" },
            ],
            body: (values, row) => ({ ...values, scrip: row.id }) },
          remover: { permission: "sales.delete_scripline", url: (line) => `/api/sales/scrip-lines/${String(line.id)}/`, when: draft },
        },
        {
          title: "Sold and used", permission: "sales.view_scripuse", endpoint: "/api/sales/scrip-uses/",
          query: (row) => ({ scrip: String(row.id) }),
          columns: [
            { key: "date", label: "Date", kind: "date" },
            { key: "kind", label: "", render: (row) => USE_KIND[String(row.kind)] ?? String(row.kind) },
            { key: "face", label: "Face", kind: "money" }, { key: "price", label: "Price", kind: "money" },
            { key: "loss", label: "Loss", kind: "money" }, { key: "reference", label: "Reference" },
            { key: "reversed", label: "", render: (row) => (row.reversed ? "Reversed" : "") },
          ],
          adder: { label: "Sell", permission: "sales.add_scripuse", url: () => "/api/sales/scrip-uses/sell/", when: left,
            fields: [
              { key: "face", label: "Face sold", kind: "money" },
              { key: "price", label: "Price received", kind: "money" },
              { key: "bank_account", label: "Into", kind: "ref", ref: MONEY_IN },
              { key: "date", label: "Sold on", kind: "date" },
              { key: "reference", label: "Buyer or broker's reference" },
            ],
            body: (values, row) => ({ ...values, scrip: row.id }) },
          rowAction: { label: "Reverse", permission: "sales.change_scripuse",
            url: (use) => `/api/sales/scrip-uses/${String(use.id)}/reverse/`,
            when: (use) => !use.reversed && use.kind !== "duty", done: "Reversed",
            confirm: "Reverse this? Its entry is reversed today and the scrip holds it again." },
        },
      ]}
    />
  );
}
