import { dateTime } from "../lib/format";
import { ListView, type Column } from "./ListView";

type Row = Record<string, unknown> & { id: number };

const columns: Column<Row>[] = [
  { key: "party_name", label: "Customer" },
  { key: "name", label: "Person" },
  { key: "email", label: "Signs in as" },
  { key: "status", label: "Account", render: (row) => (row.status === "closed" ? "Closed" : "Open") },
  { key: "last_login", label: "Last signed in", render: (row) => dateTime(row.last_login as string | null) },
];

/** Customers' people given an account on the customer portal (apps/portal): made, invited, closed and reopened here. */
export default function PortalAccounts() {
  return (
    <ListView<Row>
      title="Portal accounts"
      noun={["portal account", "portal accounts"]}
      endpoint="/api/portal/accounts/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/sales/portal-accounts/${row.id}`}
      searchHint="Person, address or customer"
      create={{ href: "/sales/portal-accounts/new", permission: "portal.add_portalaccount" }}
    />
  );
}
