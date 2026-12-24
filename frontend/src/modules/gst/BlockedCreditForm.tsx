import { date, money } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";

const CLAUSES: [string, string][] = [
  ["a", "17(5)(a): motor vehicles and conveyances"],
  ["aa", "17(5)(aa): vessels and aircraft"],
  ["ab", "17(5)(ab): insurance, servicing and repair of those"],
  ["b", "17(5)(b): food, beauty, health, membership, travel benefits"],
  ["c", "17(5)(c): works contract for immovable property"],
  ["d", "17(5)(d): construction of immovable property on own account"],
  ["e", "17(5)(e): tax paid under composition"],
  ["fa", "17(5)(fa): corporate social responsibility"],
  ["g", "17(5)(g): personal consumption"],
  ["h", "17(5)(h): lost, stolen, destroyed, written off, gifts and free samples"],
  ["i", "17(5)(i): tax paid under sections 74, 129 or 130"],
];

/**
 * One bill line whose tax section 17(5) blocks. Its tax is claimed and taken back in the same GSTR-3B and booked
 * to the blocked-credit expense as the filing is recorded; once a filed return reported the bill, the flag stays.
 */
export default function BlockedCreditForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/blocked-credits/"
      back="/accounts/blocked-credits"
      backLabel="Blocked credit"
      newTitle="Block a bill line's credit"
      heading={(row) => `${String(row.bill_number ?? "")}: ${String(row.clause_label ?? "")}`}
      permissions={{ add: "gst.add_blockedcredit", change: "gst.change_blockedcredit", delete: "gst.delete_blockedcredit" }}
      fields={[
        { key: "bill_line", label: "Bill line", kind: "pick", pick: {
          endpoint: "/api/purchasing/bill-lines/", permission: "purchasing.view_billline",
          // Found by bill number, supplier or what it bought (BillLineViewSet.search_fields), named as people know it.
          label: (row) => `${String(row.bill_number || "Draft bill")} · ${String(row.vendor_name ?? "")}: ${String(row.label ?? "")}`,
          detail: (row) => `${date(row.bill_date as string)} · tax ${money(row.tax_total as string)} on ${money(row.net_amount as string)}`,
        } },
        { key: "clause", label: "Blocked by", kind: "choice", choices: CLAUSES },
        { key: "reason", label: "Why", kind: "textarea" },
        { key: "bill_number", label: "Bill", existingOnly: true, readOnly: true },
        { key: "vendor_name", label: "Supplier", existingOnly: true, readOnly: true },
      ]}
    />
  );
}
