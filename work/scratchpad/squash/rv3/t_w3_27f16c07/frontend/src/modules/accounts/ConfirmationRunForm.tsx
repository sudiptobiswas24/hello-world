import { RecordScreen, type FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

const SIDES: [string, string][] = [["payable", "Vendors: what we owe"], ["receivable", "Customers: what is owed to us"]];
const STATUS: Record<string, string> = { awaiting: "Awaiting reply", agreed: "Agreed", differs: "Differs" };

/** A party of the run's side: its vendors or its customers. */
const partyOf = (side: unknown): FieldDef["pick"] => ({
  endpoint: "/api/core/parties/", permission: "core.view_party",
  query: { role_assignments__role: side === "receivable" ? "customer" : "vendor" },
  label: (row: Row) => `${String(row.code)} · ${String(row.name)}`,
});

/**
 * One run of balance confirmations: a day and a side. Each party written to gets a letter of its balance at the close
 * of that day, kept as told, whatever is posted back into the day later. Its day and side are fixed once made; a run
 * with no letter sent or answered can be deleted, and a letter added again.
 */
export default function ConfirmationRunForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/balance-confirmation-runs/"
      back="/accounts/balance-confirmations"
      backLabel="Balance confirmations"
      newTitle="New balance confirmation run"
      heading={(row) => `Balance confirmations ${String(row.number ?? "")}`}
      state={(row) => (Number(row.letters ?? 0) === 0 ? { label: "No letters", tone: "draft" }
        : Number(row.answered) === Number(row.letters) ? { label: "All answered", tone: "done" }
          : { label: `${String(row.answered)} of ${String(row.letters)} answered`, tone: "open" })}
      permissions={{ add: "accounting.add_balanceconfirmationrun", change: "accounting.change_balanceconfirmationrun",
        delete: "accounting.delete_balanceconfirmationrun" }}
      fields={[
        { key: "as_at", label: "As at", kind: "date", createOnly: true, hint: "The balances at the close of this day" },
        { key: "side", label: "Of", kind: "choice", choices: SIDES, initial: "payable", createOnly: true },
        { key: "note", label: "Note", kind: "textarea", wide: true, hint: "Printed on each letter above its balance" },
      ]}
      actions={[
        { label: "Write to every party with a balance", path: "add_every_party", permission: "accounting.add_balanceconfirmation",
          primary: true, done: (result) => `${String(result.added)} letters written` },
      ]}
      panels={[{
        title: "Letters", permission: "accounting.view_balanceconfirmation", endpoint: "/api/accounting/balance-confirmations/",
        query: (run) => ({ run: String(run.id) }),
        href: (row) => `/accounts/confirmation-letters/${String(row.id)}`,
        columns: [
          { key: "number", label: "Letter", width: "11rem" },
          { key: "party_code", label: "Party", width: "7rem" },
          { key: "party_name", label: "" },
          { key: "balance", label: "Balance as told", kind: "money", width: "10rem" },
          { key: "status", label: "Reply", width: "9rem", render: (row) => STATUS[String(row.status)] ?? String(row.status) },
          { key: "emailed_to", label: "Emailed to", width: "12rem" },
        ],
        adder: {
          label: "Write to a party", permission: "accounting.add_balanceconfirmation",
          url: () => "/api/accounting/balance-confirmations/",
          fields: (run) => [{ key: "party", label: "Party", kind: "pick", pick: partyOf(run.side) }],
          body: (values, run) => ({ party: values.party, run: run.id }),
        },
      }]}
    />
  );
}
