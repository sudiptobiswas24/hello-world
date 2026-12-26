import { RecordScreen } from "../../views/RecordScreen";
import { ITEM } from "./extraRefs";

const ROW_KINDS: [string, string][] = [["item", "Item"], ["section", "Section heading"], ["note", "Note"]];

/** A template's rows in order: headings, notes, and items with a quantity and, where it fixes one, a price. */
export default function QuotationTemplateForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/quotation-templates/"
      back="/sales/quotation-templates"
      backLabel="Quotation templates"
      newTitle="New quotation template"
      heading={(row) => String(row.name ?? "")}
      state={(row) => (row.is_active ? { label: "In use", tone: "open" } : { label: "Retired", tone: "cancelled" })}
      permissions={{ add: "sales.add_quotationtemplate", change: "sales.change_quotationtemplate", delete: "sales.delete_quotationtemplate" }}
      fields={[
        { key: "name", label: "Name" },
        { key: "is_active", label: "In use", kind: "bool", initial: true },
        { key: "notes", label: "For", kind: "textarea", wide: true, hint: "What it is for, for whoever picks it" },
      ]}
      panels={[
        {
          title: "Rows", permission: "sales.view_quotationtemplateline", endpoint: "/api/sales/quotation-template-lines/",
          query: (row) => ({ template: String(row.id) }),
          columns: [
            { key: "position", label: "Place" },
            { key: "kind", label: "Kind", render: (row) => ROW_KINDS.find(([key]) => key === row.kind)?.[1] ?? String(row.kind) },
            { key: "item_label", label: "Item" },
            { key: "quantity", label: "Quantity", kind: "quantity" },
            { key: "unit_price", label: "Price", kind: "money" },
            { key: "text", label: "Reads" },
          ],
          adder: { label: "Add a row", permission: "sales.add_quotationtemplateline", url: () => "/api/sales/quotation-template-lines/",
            fields: [
              { key: "position", label: "Place", kind: "integer", initial: "1" },
              { key: "kind", label: "Kind", kind: "choice", choices: ROW_KINDS, initial: "item" },
              { key: "item", label: "Item", kind: "pick", pick: ITEM },
              { key: "quantity", label: "Quantity", kind: "decimal" },
              { key: "unit_price", label: "Price", kind: "money", hint: "Empty: the customer's price" },
              { key: "text", label: "Reads", kind: "textarea", hint: "The heading or the note; for an item, its description" },
            ],
            body: (values, template) => ({ ...values, template: template.id }) },
          remover: { permission: "sales.delete_quotationtemplateline", url: (row) => `/api/sales/quotation-template-lines/${String(row.id)}/` },
        },
      ]}
    />
  );
}
