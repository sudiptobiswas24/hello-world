import { useGet } from "../api/hooks";
import { dateTime } from "../lib/format";
import { ConditionsEditor, type Asked, type Condition } from "./Conditions";
import { ListView, type Column } from "./ListView";
import { RecordScreen, type FieldDef } from "./RecordScreen";

type Row = Record<string, unknown> & { id: number };

interface Kind {
  id: number;
  label: string;
  model: string;
  events: [string, string][];
  asked: Asked[];
  changes: Asked[];
  people: { key: string; label: string }[];
  settable: Asked[];
  /** For a WhatsApp message: whose people are written to, and what may fill a template's places. */
  parties: { key: string; label: string }[];
  fills: { key: string; label: string }[];
}
interface Kinds { kinds: Kind[]; ops: [string, string][]; actions: [string, string][]; follow_up_kinds: [string, string][] }

const RULES = "/api/core/rules/";
const KINDS = "/api/core/rules/kinds/";
const LOGINS = { endpoint: "/api/core/users/", permission: "auth.view_user", label: (row: Row) => String(row.full_name || row.username) };
const ROLES: FieldDef["ref"] = { endpoint: "/api/core/roles/", permission: "auth.view_group", label: (row: Row) => String(row.name) };
const TEMPLATES: FieldDef["ref"] = {
  endpoint: "/api/core/whatsapp-templates/", permission: "core.view_whatsapptemplate", query: { active: "true" },
  label: (row: Row) => `${String(row.purpose)} (${String(row.name)}, ${String(row.places)} places)`,
};

const columns: Column<Row>[] = [
  { key: "name", label: "Rule", sort: "name" },
  { key: "model_label", label: "Watches" },
  { key: "event_label", label: "When it" },
  { key: "action_label", label: "Then" },
  { key: "active", label: "On", width: "4rem", render: (row) => (row.active ? "Yes" : "No") },
  { key: "runs", label: "Runs", width: "5rem" },
];

/** The plant's rules: when something happens to a kind of record and its conditions hold, tell, set or plan. */
export default function RuleList() {
  return (
    <ListView<Row> title="Rules" endpoint={RULES} columns={columns} rowHref={(row) => `/settings/rules/${row.id}`}
      create={{ href: "/settings/rules/new", permission: "core.add_rule" }} noun={["rule", "rules"]} searchHint="Name, message"
      emptyHint="A rule tells a role, sets a field, plans a follow-up or sends a WhatsApp message when something happens to a record." />
  );
}

function fieldsFor(kinds: Kinds | undefined) {
  return (value: Row): FieldDef[] => {
    const kind = kinds?.kinds.find((one) => one.id === Number(value.model));
    const action = String(value.action ?? "");
    const event = String(value.event ?? "");
    const fields: FieldDef[] = [
      { key: "name", label: "Name", hint: "What it is for: Big orders to the AR Manager" },
      { key: "active", label: "On", kind: "bool", initial: false, hint: "Switch it on once its conditions are set." },
      { key: "model", label: "Watches", kind: "choice", choices: (kinds?.kinds ?? []).map((one) => [String(one.id), one.label]) },
      { key: "event", label: "When it", kind: "choice", choices: kind?.events ?? [["created", "Is made"], ["changed", "Has a field changed"]] },
    ];
    if (event === "changed") {
      fields.push(
        { key: "field", label: "Field", kind: "choice", choices: (kind?.changes ?? []).map((one) => [one.key, one.label]) },
        { key: "to_value", label: "Changes to", hint: "Empty: any change. A choice by its key (posted), a yes or no as true or false." },
      );
    }
    fields.push({ key: "action", label: "Then", kind: "choice", choices: kinds?.actions ?? [] });
    if (action === "notify") {
      fields.push(
        { key: "notify_role", label: "Tell the role", kind: "ref", ref: ROLES },
        { key: "message", label: "Saying", hint: "The record is named after it" },
      );
    } else if (action === "set") {
      fields.push(
        { key: "set_field", label: "Set", kind: "choice", choices: (kind?.settable ?? []).map((one) => [one.key, one.label]),
          hint: "Only what its list sets on many rows at once" },
        { key: "set_value", label: "To", hint: "A choice by its key, a record by its id, a day as 2026-12-31; empty for nothing" },
      );
    } else if (action === "follow_up") {
      fields.push(
        { key: "message", label: "To do", hint: "The record is named after it" },
        { key: "follow_up_kind", label: "Kind", kind: "choice", choices: kinds?.follow_up_kinds ?? [], initial: "todo" },
        { key: "follow_up_to", label: "For the record's", kind: "choice", choices: (kind?.people ?? []).map((one) => [one.key, one.label]) },
        { key: "follow_up_login", label: "Or for", kind: "ref", ref: LOGINS },
        { key: "follow_up_days", label: "Due after (days)", kind: "integer", initial: 0 },
      );
    } else if (action === "whatsapp") {
      const fills = (kind?.fills ?? []).map((one) => one.key);
      fields.push(
        { key: "whatsapp_template", label: "Template", kind: "ref", ref: TEMPLATES },
        { key: "whatsapp_to", label: "To the people of", kind: "choice", choices: (kind?.parties ?? []).map((one) => [one.key, one.label]),
          hint: "Each of its contacts who agreed to WhatsApp messages is written to; nobody else" },
        { key: "whatsapp_params", label: "Fills its places with", wide: true,
          hint: `In order, with commas: ${fills.slice(0, 14).join(", ")}${fills.length > 14 ? "…" : ""}. A field of a record it points at as invoice__number.` },
      );
    }
    return fields;
  };
}

/**
 * One rule. What it watches and does is fixed once it has run (its runs are runs of what it was): it is switched off
 * and another made. Its conditions are below, and what it did, record by record.
 */
export function RuleForm() {
  const kinds = useGet<Kinds>(KINDS);
  return (
    <RecordScreen
      endpoint={RULES}
      back="/settings/rules"
      backLabel="Rules"
      newTitle="New rule"
      heading={(row) => String(row.name ?? "")}
      state={(row) => (row.active ? { label: "on", tone: "posted" } : { label: "off", tone: "cancelled" })}
      permissions={{ add: "core.add_rule", change: "core.change_rule", delete: "core.delete_rule" }}
      deletable={(row) => Number(row.runs) === 0}
      fields={fieldsFor(kinds.data)}
      note={(row) => (row && Number(row.runs) > 0
        ? <p className="muted">It has run: what it watches and does stays as it is. Switch it off and make another to change them.</p>
        : null)}
      below={(row, editable) => {
        const kind = kinds.data?.kinds.find((one) => one.id === Number(row.model));
        return (
          <ConditionsEditor path={`${RULES}${row.id}/`} conditions={(row.conditions as Condition[]) ?? []}
            asked={kind?.asked ?? []} ops={kinds.data?.ops ?? []} editable={editable} />
        );
      }}
      panels={[{
        title: "What it did",
        permission: "core.view_rulerun",
        endpoint: "/api/core/rule-runs/",
        query: (row) => ({ rule: String(row.id) }),
        columns: [
          { key: "at", label: "When", width: "11rem", render: (row) => dateTime(String(row.at)) },
          { key: "record", label: "Record" },
          { key: "done", label: "Done", width: "4rem", render: (row) => (row.done ? "Yes" : "Refused") },
          { key: "words", label: "What" },
        ],
      }]}
    />
  );
}
