import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { activitiesPanel, ACTIVITY_PLAN_REF, CAMPAIGN_REF, LEAD_PICK, LEAD_TONES, REP_PICK, SOURCES } from "./crmRefs";

type Row = Record<string, unknown> & { id: number };
const open = (row: Row) => row.status === "new" || row.status === "working";

/** A lead's fields, kept here so a test can read what a new lead starts as. */
export const LEAD_FIELDS: FieldDef[] = [
  { key: "company_name", label: "Who asked" },
  { key: "contact_name", label: "Contact" },
  { key: "phone", label: "Phone" },
  { key: "email", label: "Email" },
  { key: "city", label: "City" },
  { key: "state", label: "State" },
  { key: "source", label: "From", kind: "choice", choices: SOURCES, initial: "other" },
  { key: "campaign", label: "Campaign", kind: "ref", ref: CAMPAIGN_REF },
  { key: "interest", label: "What they asked for", wide: true, hint: "50 kg cement sacks, twenty thousand a month" },
  { key: "owner", label: "Rep", kind: "pick", pick: REP_PICK, hint: "A rep's leads are their own; empty, any rep may take it", show: (row) => String(row.owner_name || "Nobody yet") },
  // The server keeps the state and moves it by Being worked, Convert and Lost: sent, it was dropped (O565). A new
  // lead starts at New, shown so and never sent (O588); Being worked takes it up (O571).
  { key: "status", label: "Status", kind: "choice", choices: [["new", "New"], ["working", "Being worked"]], readOnly: true, initial: "new" },
  { key: "score_summary", label: "How warm", readOnly: true, existingOnly: true, wide: true,
    show: (row) => (open(row) ? `${String(row.score ?? "")} of 100: ${String(row.score_summary ?? "")}` : String(row.score_summary ?? "")) },
  { key: "converted_party_name", label: "Became", readOnly: true, existingOnly: true },
  { key: "converted_on", label: "On", kind: "date", readOnly: true, existingOnly: true },
  { key: "lost_reason", label: "Lost because", readOnly: true, existingOnly: true },
  { key: "merged_into_label", label: "Merged into", readOnly: true, existingOnly: true, show: (row) => String(row.merged_into_label || "—") },
];

/**
 * One enquiry: who asked, for what, from where. Converted, it becomes a
 * customer the rep carries and its first opportunity; lost, it says
 * why. Either way it then stands as it was.
 */
export default function LeadForm() {
  return (
    <RecordScreen
      trail="sales.lead"
      endpoint="/api/sales/leads/"
      back="/sales/leads"
      backLabel="Leads"
      newTitle="New lead"
      heading={(row) => `${String(row.number ?? "")} · ${String(row.company_name ?? "")}`}
      state={(row) => (row.status ? { label: String(row.status), tone: LEAD_TONES[String(row.status)] ?? "draft" } : null)}
      permissions={{ add: "sales.add_lead", change: "sales.change_lead", delete: "sales.delete_lead" }}
      editable={open}
      fields={LEAD_FIELDS}
      actions={[
        { label: "Take it", path: "take", permission: "sales.change_lead", when: (row) => open(row) && !row.owner, done: "Yours" },
        { label: "Being worked", path: "work", permission: "sales.change_lead", when: (row) => row.status === "new", done: "Being worked" },
        { label: "Email them", path: "send", permission: "sales.change_lead", when: (row) => open(row) && Boolean(row.email),
          done: "Sent", fields: [
            { key: "subject", label: "Subject", kind: "text" },
            { key: "body", label: "Message", kind: "textarea", wide: true },
          ] },
        { label: "Convert to a customer", path: "convert", permission: "sales.add_opportunity", when: open, primary: true,
          done: "Customer made, with its first opportunity",
          fields: [
            { key: "code", label: "Customer code", hint: "Short and unique, as the office types it" },
            { key: "name", label: "Name", hint: "Empty takes the company name as asked" },
          ],
          then: (result) => `/sales/opportunities/${String(result.opportunity)}` },
        { label: "Lost", path: "lose", permission: "sales.change_lead", when: open, danger: true, done: "Lost",
          fields: [{ key: "reason", label: "Why", kind: "text" }] },
        // One enquiry entered twice (L13): the other closed into this one, which takes its calls and missing details.
        { label: "Merge in a duplicate", path: "merge", url: () => "/api/sales/lead-merges/merge/", permission: "sales.add_leadmerge",
          when: open, fields: [{ key: "merged", label: "The duplicate", kind: "pick", pick: LEAD_PICK }],
          body: (values, record) => ({ merged: values.merged, survivor: record.id }), done: "Merged" },
        { label: "Undo the merge", path: "undo", url: (row) => `/api/sales/lead-merges/${String(row.standing_merge)}/undo/`,
          permission: "sales.change_leadmerge", when: (row) => row.status === "merged" && Boolean(row.standing_merge), danger: true,
          fields: [{ key: "reason", label: "Why they are not one lead", kind: "text" }], done: "Merge undone" },
        // Planned calls and visits, each due on its day (L13); withdrawn, those not done go.
        { label: "Plan calls and visits", path: "plan", url: () => "/api/sales/activity-plans/start/", permission: "sales.add_activity",
          when: open, fields: [
            { key: "plan", label: "Plan", kind: "ref", ref: ACTIVITY_PLAN_REF },
            { key: "start_on", label: "Starting", kind: "date" },
          ],
          body: (values, record) => ({ ...values, lead: record.id }),
          done: (result) => `Planned: ${String(result.planned)}` },
        { label: "Withdraw a plan", path: "withdraw", url: () => "/api/sales/activity-plans/withdraw/", permission: "sales.delete_activity",
          when: open, danger: true, fields: [{ key: "plan", label: "Plan", kind: "ref", ref: ACTIVITY_PLAN_REF }],
          body: (values, record) => ({ ...values, lead: record.id }),
          done: (result) => `Withdrawn: ${String(result.withdrawn)} not yet done` },
      ]}
      panels={[activitiesPanel("lead", open)]}
    />
  );
}
