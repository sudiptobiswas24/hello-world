import { ListView, type Column } from "../../views/ListView";

interface Licence { id: number; number: string; standard: string; valid_from: string; valid_to: string; item_skus: string; [key: string]: unknown }

const columns: Column<Licence>[] = [
  { key: "number", label: "Licence", sort: "number", width: "12rem" },
  { key: "standard", label: "Standard", width: "12rem" },
  { key: "item_skus", label: "Products" },
  { key: "valid_from", label: "From", kind: "date", width: "9rem" },
  { key: "valid_to", label: "To", kind: "date", sort: "valid_to", width: "9rem" },
];

/** The plant's BIS licences (L29): the standard each marks to, its products and the days it is valid. */
export default function BisLicences() {
  return (
    <ListView<Licence>
      title="BIS licences"
      noun={["licence", "licences"]}
      endpoint="/api/quality/bis-licences/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/quality/bis-licences/${row.id}`}
      searchHint="Licence number or standard"
      create={{ href: "/quality/bis-licences/new", permission: "quality.add_bislicence" }}
    />
  );
}
