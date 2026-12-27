import { useGet } from "../../api/hooks";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { RecordScreen } from "../../views/RecordScreen";

type Obligation = { obligation: string; label: string };

/**
 * One due date the law sets, from the first period it applies to. Changed, it waits for confirming again. What it
 * may be kept for is the server's, by what each obligation is: a statement's form is named for its quarter on the
 * calendar, never written here (O967).
 */
export default function DueDateForm() {
  const obligations = useGet<Obligation[]>("/api/gst/due-dates/obligations/");
  if (obligations.isError) return <ErrorPanel error={obligations.error} retry={() => void obligations.refetch()} />;
  if (!obligations.data) return <div className="loading">Opening…</div>;
  return (
    <RecordScreen
      endpoint="/api/gst/due-dates/"
      back="/settings/due-dates"
      backLabel="Due dates"
      newTitle="New due date"
      heading={(row) => `${String(row.obligation_label ?? "")}: day ${String(row.day ?? "")} from ${String(row.applies_from ?? "")}`}
      state={(row) => (row.confirmed_on ? { label: "Confirmed", tone: "done" } : { label: "To confirm", tone: "draft" })}
      permissions={{ add: "accounting.add_duedaterule", change: "accounting.change_duedaterule", delete: "accounting.delete_duedaterule" }}
      deletable={(row) => !row.kept_because}
      note={(row) => (row?.kept_because ? <p className="muted">{String(row.kept_because)}</p> : null)}
      fields={[
        { key: "obligation", label: "Obligation", kind: "choice", choices: obligations.data.map((one) => [one.obligation, one.label]), show: (row) => String(row.obligation_label ?? "") },
        { key: "region", label: "State", hint: "For professional tax, the state's code (MH); empty for the country's law" },
        { key: "applies_from", label: "First period from", kind: "date" },
        { key: "period_end_month", label: "Periods ending in month", kind: "integer", initial: 0,
          hint: "1 to 12 for those periods only (March's TDS); 0 for every other period" },
        { key: "months_after", label: "Months after the period", kind: "integer", hint: "1: the month after; 0: the period's own last month" },
        { key: "day", label: "Day", kind: "integer", hint: "Past the month's end, its last day (31: the last day of any month)" },
        { key: "portion_percent", label: "Share of the year's tax", kind: "decimal", places: 4, hint: "Advance tax only: all instalments to date" },
        { key: "authority", label: "Authority", wide: true, hint: "The section, rule or notification" },
        { key: "confirmed_on", label: "Confirmed on", kind: "date", existingOnly: true, readOnly: true },
      ]}
      actions={[
        { label: "Confirm", path: "confirm", permission: "accounting.confirm_duedaterule", when: (row) => !row.confirmed_on,
          body: (_values, record) => ({ obligation: record.obligation, region: record.region, applies_from: record.applies_from,
            period_end_month: record.period_end_month, months_after: record.months_after, day: record.day,
            portion_percent: record.portion_percent }),
          done: "Confirmed: read from its first period" },
      ]}
    />
  );
}
