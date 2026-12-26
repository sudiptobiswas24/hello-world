import { RecordScreen } from "../../views/RecordScreen";
import { CUSTOMER, ITEM } from "./extraRefs";
import { VERSION_STATUS } from "./artworkRefs";

/**
 * A printed bag's artwork for one customer. Each change is a version, drawn here, sent to the customer and
 * answered by them (on the version's own page). A production order for the bag is released only once the latest
 * version the customer was sent is approved.
 */
export default function ArtworkForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/artworks/"
      back="/sales/artworks"
      backLabel="Artwork"
      newTitle="New artwork"
      heading={(row) => String(row.title ?? "")}
      state={(row) => (row.is_active ? { label: "In use", tone: "open" } : { label: "Retired", tone: "cancelled" })}
      permissions={{ add: "sales.add_artwork", change: "sales.change_artwork", delete: "sales.delete_artwork" }}
      fields={[
        { key: "customer", label: "Customer", kind: "pick", pick: CUSTOMER, createOnly: true, show: (row) => String(row.customer_name ?? "") },
        { key: "item", label: "Printed bag", kind: "pick", pick: ITEM, createOnly: true,
          show: (row) => `${String(row.item_sku ?? "")} · ${String(row.item_name ?? "")}` },
        { key: "title", label: "Title", wide: true },
        { key: "is_active", label: "In use", kind: "bool", initial: true, hint: "Off when the bag is no longer printed so: the customer's bag then waits for the artwork it prints now, approved" },
        { key: "latest_status", label: "Latest version", readOnly: true, existingOnly: true,
          show: (row) => (row.latest_number ? `v${String(row.latest_number)}: ${VERSION_STATUS[String(row.latest_status)]}` : "Nothing drawn") },
      ]}
      panels={[
        {
          title: "Versions", permission: "sales.view_artworkversion", endpoint: "/api/sales/artwork-versions/",
          query: (row) => ({ artwork: String(row.id) }),
          href: (version) => `/sales/artwork-versions/${String(version.id)}`,
          columns: [
            { key: "number", label: "Version", render: (version) => `v${String(version.number)}` },
            { key: "changes", label: "What it changes" },
            { key: "status", label: "State", render: (version) => VERSION_STATUS[String(version.status)] ?? String(version.status) },
            { key: "decided_by", label: "Answered by" },
            { key: "decided_on", label: "On", kind: "date" },
          ],
          adder: { label: "Draw a version", permission: "sales.add_artworkversion", url: () => "/api/sales/artwork-versions/",
            fields: [
              { key: "changes", label: "What it changes", kind: "textarea" },
              { key: "file_reference", label: "Drawing", hint: "Its file name, or the mail it went in" },
            ],
            body: (values, artwork) => ({ ...values, artwork: artwork.id }) },
        },
      ]}
    />
  );
}
