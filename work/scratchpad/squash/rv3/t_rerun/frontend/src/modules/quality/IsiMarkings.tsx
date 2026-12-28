import { count } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Marking { id: number; marked_on: string; lot_code: string; sku: string; licence_number: string; bags: number; voided_at: string | null; [key: string]: unknown }

const columns: Column<Marking>[] = [
  { key: "marked_on", label: "Marked on", kind: "date", sort: "marked_on", width: "9rem" },
  { key: "lot_code", label: "Lot", width: "10rem" },
  { key: "sku", label: "Product", width: "10rem" },
  { key: "licence_number", label: "Licence" },
  { key: "bags", label: "Bags", kind: "quantity", width: "8rem", render: (row) => count(row.bags) },
  { key: "voided_at", label: "", width: "6rem", render: (row) => (row.voided_at ? "Voided" : "") },
];

/** The ISI marking register (L29): every lot marked, under which licence and how many bags. */
export default function IsiMarkings() {
  return (
    <ListView<Marking>
      title="ISI marking register"
      noun={["marking", "markings"]}
      endpoint="/api/quality/isi-markings/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/quality/isi-markings/${row.id}`}
      searchHint="Lot, product or licence"
      facets={[{ label: "Standing", params: { voided_at__isnull: "true" } }]}
      create={{ href: "/quality/isi-markings/new", permission: "quality.add_isimarking" }}
    />
  );
}
