import { RecordScreen } from "../../views/RecordScreen";
import { ITEM } from "./extraRefs";

export const BILLS: [string, string][] = [["", "As the order does"], ["ordered", "Bill what was ordered"], ["delivered", "Bill what was delivered"]];
export const SHIPS: [string, string][] = [["", "In parts"], ["parts", "Ship in parts, as it is ready"], ["complete", "Ship complete, in one delivery"]];

/**
 * How one item bills and ships (L22). An order line takes these as it is written, where it says nothing of its
 * own; a change here reaches no line already written. Printing plates bill what was ordered; a printed job the
 * customer takes whole ships complete, and a delivery of part of it is refused.
 */
export default function ItemTermsForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/item-sales-terms/"
      back="/sales/item-terms"
      backLabel="Billing and shipping by item"
      newTitle="New item policy"
      heading={(row) => String(row.item_label ?? "")}
      permissions={{ add: "sales.add_itemsalesterms", change: "sales.change_itemsalesterms", delete: "sales.delete_itemsalesterms" }}
      fields={[
        { key: "item", label: "Item", kind: "pick", pick: ITEM, createOnly: true, show: (row) => String(row.item_label ?? "") },
        { key: "invoice_policy", label: "Bills", kind: "choice", choices: BILLS, initial: "" },
        { key: "shipping_policy", label: "Ships", kind: "choice", choices: SHIPS, initial: "" },
      ]}
    />
  );
}
