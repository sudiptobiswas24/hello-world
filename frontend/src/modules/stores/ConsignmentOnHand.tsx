import { quantity } from "../../lib/format";
import { ReportView } from "../../views/ReportView";

interface Row { item: string; warehouse: string; vendor: string; quantity: string; [key: string]: unknown }

/** The vendor's stock on our shelf: ours to draw, theirs until drawn, and billed as it is. */
export default function ConsignmentOnHand() {
  return (
    <ReportView<Row[], Row>
      title="Consignment on hand"
      endpoint="/api/purchasing/purchasing-reports/consignment/"
      params={[]}
      rows={(data) => data.map((row, index) => ({ ...row, id: index }))}
      columns={[
        { key: "vendor", label: "Vendor" },
        { key: "item", label: "Item" },
        { key: "warehouse", label: "Warehouse", width: "10rem" },
        { key: "quantity", label: "On hand", kind: "quantity", render: (row) => quantity(row.quantity) },
      ]}
      empty="No vendor's stock on the shelf."
    />
  );
}
