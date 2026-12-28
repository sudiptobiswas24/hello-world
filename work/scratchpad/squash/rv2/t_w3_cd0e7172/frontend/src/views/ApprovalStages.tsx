import { useGet } from "../api/hooks";
import { ConditionsEditor, type Asked, type Condition } from "./Conditions";
import { ListView, type Column } from "./ListView";
import { RecordScreen, type FieldDef } from "./RecordScreen";

type Row = Record<string, unknown> & { id: number };
interface Kind { id: number; label: string; model: string; asked: Asked[]; approved_with: string }
interface Kinds { kinds: Kind[]; ops: [string, string][] }

const STAGES = "/api/core/approval-stages/";
const KINDS = "/api/core/approval-stages/kinds/";
const ROLES: FieldDef["ref"] = { endpoint: "/api/core/roles/", permission: "auth.view_group", label: (row: Row) => String(row.name) };

const columns: Column<Row>[] = [
  { key: "document_label", label: "Document" },
  { key: "sequence", label: "Stage", sort: "sequence", width: "5rem" },
  { key: "name", label: "Name" },
  { key: "role_name", label: "Approved by" },
  { key: "from_amount", label: "From", kind: "money", width: "9rem" },
  { key: "active", label: "On", width: "4rem", render: (row) => (row.active ? "Yes" : "No") },
  { key: "approvals", label: "Approved", width: "6rem" },
];

/** The kinds of document approved in stages, and each stage's turn, role and amount. */
export default function ApprovalStageList() {
  return (
    <ListView<Row> title="Approval stages" endpoint={STAGES} columns={columns} rowHref={(row) => `/settings/approval-stages/${row.id}`}
      create={{ href: "/settings/approval-stages/new", permission: "core.add_approvalstage" }} noun={["stage", "stages"]}
      searchHint="Name, role" emptyHint="Without stages a document is approved once, by whoever may approve it, as its own policy says." />
  );
}

/**
 * One stage of a kind of document's approval: its turn, the role that approves it, and from what amount or on what
 * condition it is asked. Fixed once it has approved a document: switched off, and another made.
 */
export function ApprovalStageForm() {
  const kinds = useGet<Kinds>(KINDS);
  return (
    <RecordScreen
      endpoint={STAGES}
      back="/settings/approval-stages"
      backLabel="Approval stages"
      newTitle="New approval stage"
      heading={(row) => `${String(row.document_label ?? "")} · stage ${String(row.sequence ?? "")}`}
      state={(row) => (row.active ? null : { label: "off", tone: "cancelled" })}
      permissions={{ add: "core.add_approvalstage", change: "core.change_approvalstage", delete: "core.delete_approvalstage" }}
      deletable={(row) => Number(row.approvals) === 0}
      fields={[
        { key: "document", label: "Document", kind: "choice", choices: (kinds.data?.kinds ?? []).map((one) => [String(one.id), one.label]) },
        { key: "sequence", label: "Stage", kind: "integer", initial: 1, hint: "Stage 1 approves first" },
        { key: "name", label: "Name", hint: "What it is: Sales head" },
        { key: "role", label: "Approved by", kind: "ref", ref: ROLES, hint: "A role that may approve this kind of document" },
        { key: "from_amount", label: "From", kind: "money", hint: "Asked of documents of this much or more, in the base currency; empty for every one" },
        { key: "active", label: "On", kind: "bool", initial: true },
      ]}
      below={(row, editable) => {
        const kind = kinds.data?.kinds.find((one) => one.id === Number(row.document));
        return (
          <ConditionsEditor path={`${STAGES}${row.id}/`} conditions={(row.conditions as Condition[]) ?? []}
            asked={kind?.asked ?? []} ops={kinds.data?.ops ?? []} editable={editable} />
        );
      }}
    />
  );
}
