import { aboveZero } from "../../lib/decimal";
import { RecordScreen } from "../../views/RecordScreen";
import { MONEY_IN, SHIPPING_BILL } from "./exportRefs";
import { INCENTIVE_STATUS, INCENTIVE_TONES, SCHEME, SCHEMES, SCRIP_STATUS } from "./incentiveRefs";

type Row = Record<string, unknown>;

const standing = (row: Row) => !row.voided_on;
const owed = (row: Row) => standing(row) && aboveZero(String(row.outstanding ?? "0"));

/**
 * RoDTEP or duty drawback on one shipping bill, booked as it is made at the rate in force on the bill's date: the
 * receivable debited, the income credited. RoDTEP is cleared by the scrips that credit it, drawback by the money
 * customs pay; what they never credit is written off. Booked wrong, it is voided while nothing has cleared it.
 */
export default function ExportIncentiveForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/export-incentives/"
      back="/sales/export-incentives"
      backLabel="Export incentives"
      newTitle="Book an export incentive"
      heading={(row) => `${SCHEME[String(row.scheme)] ?? ""} on SB ${String(row.sb_number ?? "")}`}
      state={(row) => ({ label: INCENTIVE_STATUS[String(row.status)] ?? String(row.status),
        tone: INCENTIVE_TONES[String(row.status)] ?? "draft" })}
      permissions={{ add: "sales.add_exportincentive" }}
      editable={() => false}
      deletable={() => false}
      fields={[
        { key: "shipping_bill", label: "Shipping bill", kind: "pick", pick: SHIPPING_BILL, createOnly: true,
          show: (row) => `${String(row.sb_number)} of ${String(row.sb_date)} at ${String(row.port_code)} · ${String(row.invoice_number)}` },
        { key: "scheme", label: "Scheme", kind: "choice", choices: SCHEMES, initial: "rodtep", createOnly: true },
        { key: "tariff_code", label: "Tariff line", createOnly: true, hint: "Blank: the invoice's goods' HSN code" },
        { key: "quantity", label: "Quantity shipped", kind: "decimal", places: 3, createOnly: true,
          hint: "In the unit the rate is capped per; needed where it is capped" },
        { key: "fob_inr", label: "FOB claimed on", kind: "money", createOnly: true,
          hint: "Blank: all the shipping bill's FOB in rupees not yet claimed under the scheme" },
        { key: "booked_on", label: "Booked on", kind: "date", createOnly: true, hint: "Blank: the shipping bill's date" },
        { key: "rate_text", label: "Rate", readOnly: true, existingOnly: true,
          show: (row) => `${String(row.rate_text)}${row.rate_confirmed ? "" : " (not yet confirmed)"}` },
        { key: "amount", label: "Booked", kind: "money", readOnly: true, existingOnly: true },
        { key: "credited", label: "Credited on scrips", kind: "money", readOnly: true, existingOnly: true },
        { key: "received", label: "Received", kind: "money", readOnly: true, existingOnly: true },
        { key: "written_off", label: "Written off", kind: "money", readOnly: true, existingOnly: true },
        { key: "outstanding", label: "Outstanding", kind: "money", readOnly: true, existingOnly: true },
        { key: "void_reason", label: "Voided because", readOnly: true, existingOnly: true,
          show: (row) => (row.voided_on ? `${String(row.void_reason)} (${String(row.voided_on)})` : "—") },
      ]}
      links={[{ label: "Export invoice", href: (row) => `/sales/exports/${String(row.invoice)}`, same: true }]}
      actions={[
        { label: "Receive drawback", path: "receive", permission: "sales.add_incentiveclearing", primary: true,
          when: (row) => row.scheme === "drawback" && owed(row),
          fields: [
            { key: "amount", label: "Amount", kind: "money" },
            { key: "bank_account", label: "Into", kind: "ref", ref: MONEY_IN },
            { key: "date", label: "Received on", kind: "date" },
            { key: "reference", label: "Scroll or bank reference" },
          ],
          done: "Drawback received" },
        { label: "Write off", path: "write_off", permission: "sales.add_incentiveclearing", when: owed,
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "date", label: "Written off on", kind: "date" }],
          done: "Written off" },
        { label: "Void", path: "void", permission: "sales.change_exportincentive", danger: true, when: standing,
          fields: [{ key: "reason", label: "Why", kind: "textarea" }, { key: "date", label: "Voided on", kind: "date" }],
          done: "Incentive voided" },
      ]}
      panels={[
        {
          title: "Scrips", permission: "sales.view_scripline", endpoint: "/api/sales/scrip-lines/",
          query: (row) => ({ incentive: String(row.id) }), href: (line) => `/sales/rodtep-scrips/${String(line.scrip)}`,
          columns: [{ key: "scrip_number", label: "Scrip" },
            { key: "scrip_status", label: "", render: (line) => SCRIP_STATUS[String(line.scrip_status)] ?? "" },
            { key: "amount", label: "Credits", kind: "money" }],
        },
        {
          title: "Received and written off", permission: "sales.view_incentiveclearing", endpoint: "/api/sales/incentive-clearings/",
          query: (row) => ({ incentive: String(row.id) }),
          columns: [
            { key: "date", label: "Date", kind: "date" },
            { key: "kind", label: "", render: (row) => (row.kind === "received" ? "Received" : "Written off") },
            { key: "amount", label: "Amount", kind: "money" }, { key: "account_name", label: "Account" },
            { key: "reference", label: "Reference" },
            { key: "reversed", label: "", render: (row) => (row.reversed ? "Reversed" : "") },
          ],
          rowAction: { label: "Reverse", permission: "sales.change_incentiveclearing",
            url: (row) => `/api/sales/incentive-clearings/${String(row.id)}/reverse/`,
            when: (row) => !row.reversed, done: "Reversed",
            confirm: "Reverse this? Its entry is reversed today and the shipping bill's incentive is outstanding again." },
        },
      ]}
    />
  );
}
