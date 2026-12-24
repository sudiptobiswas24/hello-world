import { ListView, type Column } from "../../views/ListView";

interface Movement { id: number; number: string; moved_on: string; party_name: string; packaging_code: string;
  direction: string; quantity: number; document: string; deposit_amount: string; cancelled_at: string | null; [key: string]: unknown }

const WAYS: Record<string, string> = { sent: "Ours sent", back: "Ours back", received: "Theirs in", returned: "Theirs back" };

const columns: Column<Movement>[] = [
  { key: "number", label: "Number", width: "9rem", sort: "number" },
  { key: "moved_on", label: "On", kind: "date", width: "8rem", sort: "moved_on" },
  { key: "party_name", label: "Party" },
  { key: "packaging_code", label: "Packaging", width: "8rem" },
  { key: "direction", label: "Way", width: "8rem", render: (row) => WAYS[row.direction] ?? row.direction },
  { key: "quantity", label: "How many", width: "7rem", render: (row) => String(row.quantity) },
  { key: "document", label: "With", width: "10rem" },
  { key: "deposit_amount", label: "Deposit", kind: "money", width: "9rem" },
  { key: "cancelled_at", label: "Cancelled", kind: "date", width: "8rem" },
];

/** Every pallet, core and jumbo bag that went out or came in, and with whom. */
export default function PackagingMovements() {
  return (
    <ListView<Movement>
      title="Packaging movements"
      noun={["movement", "movements"]}
      endpoint="/api/inventory/packaging-movements/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/stores/packaging-movements/${row.id}`}
      searchHint="Number, delivery or receipt, party"
      create={{ href: "/stores/packaging-movements/new", permission: "inventory.add_packagingmovement" }}
    />
  );
}
