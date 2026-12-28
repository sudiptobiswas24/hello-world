import { RecordScreen } from "../../views/RecordScreen";
import { ACCOUNT, COST_CENTRE } from "./refs";

type Row = Record<string, unknown> & { id: number };

const STATE: Record<string, { label: string; tone: string }> = {
  draft: { label: "Draft", tone: "draft" },
  running: { label: "Running", tone: "open" },
  voided: { label: "Voided", tone: "cancelled" },
};

/**
 * One prepaid expense or deferred income: what was paid or received, where it waits, where each month goes, from
 * which month and for how many. Started, its monthly plan is fixed and each month posts on its end; voided, every
 * release posted is taken back.
 */
export default function PrepaidForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/prepaid-schedules/"
      trail="accounting.prepaidschedule"
      back="/accounts/prepaids"
      backLabel="Prepaid and deferred"
      newTitle="New prepaid or deferred schedule"
      heading={(row) => `${String(row.code ?? "")} · ${String(row.description ?? "")}`}
      state={(row) => STATE[String(row.status)] ?? null}
      permissions={{ add: "accounting.add_prepaidschedule", change: "accounting.change_prepaidschedule", delete: "accounting.delete_prepaidschedule" }}
      editable={(row) => row.status === "draft"}
      deletable={(row) => row.status === "draft"}
      fields={[
        { key: "code", label: "Code", hint: "FIRE-26, AMC-26" },
        { key: "description", label: "What was paid or received", wide: true },
        { key: "kind", label: "Kind", kind: "choice", choices: [["prepaid", "Prepaid expense"], ["deferred", "Deferred income"]], initial: "prepaid" },
        { key: "held_in", label: "Waits in", kind: "pick", pick: ACCOUNT, hint: "Prepaid asset, or deferred income" },
        { key: "release_account", label: "Released to", kind: "pick", pick: ACCOUNT, hint: "The expense, or the income" },
        { key: "cost_centre", label: "Cost centre", kind: "pick", pick: COST_CENTRE },
        { key: "amount", label: "Amount", kind: "money" },
        { key: "first_month", label: "First month", kind: "date", hint: "Any day of it: each release is a month's end" },
        { key: "months", label: "Months", kind: "integer", initial: 12 },
        { key: "released", label: "Released so far", kind: "money", readOnly: true, existingOnly: true },
        { key: "voided_on", label: "Voided on", kind: "date", readOnly: true, existingOnly: true },
        { key: "void_memo", label: "Why voided", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Start", path: "start", permission: "accounting.post_journalentry", primary: true,
          when: (row) => row.status === "draft", done: "Started: the months already ended are posted" },
        { label: "Void", path: "void", permission: "accounting.post_journalentry", danger: true,
          when: (row) => row.status === "running", done: "Voided",
          fields: [
            { key: "date", label: "Dated", kind: "date", hint: "On the first release's day, every month comes back to nothing" },
            { key: "memo", label: "Why", wide: true },
          ] },
      ]}
      panels={[
        {
          title: "Releases", permission: "accounting.view_prepaidrelease", endpoint: "/api/accounting/prepaid-schedules/",
          query: () => ({}), rows: (record) => (record.releases as Row[] | undefined) ?? [],
          href: (row) => (row.entry ? `/accounts/journals/${String(row.entry)}` : ""),
          columns: [
            { key: "month_end", label: "Month's end", kind: "date", width: "9rem" },
            { key: "amount", label: "Amount", kind: "money", width: "9rem" },
            { key: "entry", label: "Posted", render: (row) => (row.entry ? `Entry ${String(row.entry)}` : "Not yet") },
            { key: "voided_entry", label: "Voided", render: (row) => (row.voided_entry ? `Entry ${String(row.voided_entry)}` : "") },
          ],
        },
      ]}
    />
  );
}
