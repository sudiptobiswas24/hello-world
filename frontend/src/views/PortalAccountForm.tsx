import { dateTime } from "../lib/format";
import { CUSTOMER } from "../modules/sales/extraRefs";
import { RecordScreen } from "./RecordScreen";

const REASON = [{ key: "reason", label: "Why", kind: "text" as const }];
const open = (row: Record<string, unknown>) => row.status !== "closed";

/**
 * One customer's person on the portal. Made, they are mailed a link to set their own password and set up their
 * phone; closed, they are signed out at once and sign in no more; reopened, they are invited again. Each step is in
 * the history below, by whom.
 */
export default function PortalAccountForm() {
  return (
    <RecordScreen
      endpoint="/api/portal/accounts/"
      back="/sales/portal-accounts"
      backLabel="Portal accounts"
      newTitle="New portal account"
      heading={(row) => `${String(row.name ?? "")} · ${String(row.party_name ?? "")}`}
      state={(row) => (row.status === "closed" ? { label: "Closed", tone: "draft" } : { label: "Open", tone: "done" })}
      permissions={{ add: "portal.add_portalaccount", change: "portal.change_portalaccount" }}
      editable={open}
      fields={[
        { key: "party", label: "Customer", kind: "pick", pick: CUSTOMER, createOnly: true },
        { key: "name", label: "Person" },
        { key: "email", label: "Their own email", createOnly: true,
          hint: "They sign in with it and the invitation goes to it; it is not changed later." },
        { key: "phone", label: "Phone" },
        { key: "invited_at", label: "Invited", readOnly: true, existingOnly: true, show: (row) => dateTime(row.invited_at as string | null) },
        { key: "enrol_by", label: "Sets up their phone by", readOnly: true, existingOnly: true,
          show: (row) => dateTime(row.enrol_by as string | null) },
        { key: "last_login", label: "Last signed in", readOnly: true, existingOnly: true,
          show: (row) => dateTime(row.last_login as string | null) },
        { key: "second_factor", label: "Phone set up", readOnly: true, existingOnly: true,
          show: (row) => (row.second_factor ? "Yes" : "Not yet") },
        { key: "closed_on", label: "Closed on", readOnly: true, existingOnly: true },
        { key: "closed_reason", label: "Why closed", readOnly: true, existingOnly: true },
        { key: "reopened_reason", label: "Why reopened", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Invite again", path: "invite", permission: "portal.change_portalaccount", when: open,
          done: "Invitation mailed: a fresh link to set their password." },
        { label: "Reset their phone", path: "reset-second-factor", permission: "portal.change_portalaccount",
          when: (row) => open(row) && row.second_factor === true, danger: true,
          done: "Their phone is forgotten and they are signed out; an invitation to set up the new one is mailed." },
        { label: "Close", path: "close", permission: "portal.close_portalaccount", when: open, danger: true,
          fields: REASON, done: "Closed: they are signed out and sign in no more." },
        { label: "Reopen", path: "reopen", permission: "portal.close_portalaccount", when: (row) => !open(row),
          fields: REASON, done: "Reopened, and invited again." },
      ]}
    />
  );
}
