import { today } from "../../forms/fields";
import { quantity } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";
import { SPEED_BASES, STAGES, UOM } from "./refs";

type Row = Record<string, unknown> & { id: number };

/** The plant's day `days` on from today, as the server's dates are written. */
function daysOn(days: number): string {
  const [y, m, d] = today().split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
}

/**
 * A bank of like machines: what it can do, the hours it works, and what
 * an hour of it costs. The rates are what every run on it is costed at.
 */
export default function WorkCentreForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/work-centres/"
      back="/making/work-centres"
      backLabel="Work centres"
      newTitle="New work centre"
      heading={(row) => `${String(row.code)} · ${String(row.name)}`}
      state={(row) => (row.is_active ? null : { label: "Inactive", tone: "draft" })}
      permissions={{ add: "manufacturing.add_workcentre", change: "manufacturing.change_workcentre",
        delete: "manufacturing.delete_workcentre" }}
      fields={[
        { key: "code", label: "Code" },
        { key: "name", label: "Name" },
        { key: "description", label: "Description", kind: "textarea" },
        { key: "stage", label: "Stage", kind: "choice", choices: [["", "What its runs make"], ...STAGES], initial: "",
          hint: "For the waste its specifications allow: say so for a lamination or printing line" },
        { key: "speed_basis", label: "Speed worked out from", kind: "choice", choices: SPEED_BASES, initial: "stated" },
        { key: "capacity_per_hour", label: "Capacity an hour", kind: "decimal", hint: "For a stated rate" },
        { key: "capacity_uom", label: "Capacity unit", kind: "ref", ref: UOM },
        { key: "tape_ends", label: "Tape ends", kind: "integer", hint: "Tape line" },
        { key: "line_speed_m_per_min", label: "Line speed m/min", kind: "decimal", hint: "Tape line or web" },
        { key: "loom_rpm", label: "Loom rpm", kind: "decimal", hint: "Circular loom" },
        { key: "shuttles", label: "Shuttles", kind: "integer", hint: "Circular loom" },
        { key: "efficiency_percent", label: "Efficiency %", kind: "decimal", initial: "100" },
        { key: "available_hours_per_day", label: "Hours a day", kind: "decimal", initial: "24" },
        { key: "working_days", label: "Working days", initial: "1234567", hint: "1 Monday to 7 Sunday" },
        { key: "holiday_region", label: "Holiday calendar" },
        { key: "operators_per_machine", label: "Operators a machine", kind: "decimal" },
        { key: "machine_rate_per_hour", label: "Machine an hour", kind: "money", initial: "0" },
        { key: "labour_rate_per_hour", label: "Labour an hour", kind: "money", initial: "0" },
        { key: "overhead_rate_per_hour", label: "Overhead an hour", kind: "money", initial: "0" },
        { key: "conversion_rate_per_hour", label: "Conversion an hour", readOnly: true },
        { key: "standard_kwh_per_hour", label: "Standard kWh an hour", kind: "decimal", places: 3 },
        { key: "is_active", label: "Active", kind: "bool", initial: true },
      ]}
      panels={[{
        title: "Machines", permission: "manufacturing.view_machine",
        endpoint: "/api/manufacturing/machines/", query: (record) => ({ work_centre: record.id }),
        href: (row) => `/making/machines/${row.id}`,
        columns: [
          { key: "code", label: "Machine", width: "9rem" },
          { key: "name", label: "Name" },
          { key: "is_active", label: "", width: "7rem", render: (row) => (row.is_active ? "" : "Inactive") },
        ],
      }, {
        // routing.capacity_report over the coming seven days: what its runs ask of it against the hours it works.
        title: "The coming week's load", permission: "manufacturing.view_workcentre", endpoint: "", query: () => ({}),
        read: { path: (record) => `/api/manufacturing/work-centres/${String(record.id)}/capacity/?start=${today()}&end=${daysOn(6)}`,
          rows: (data) => [{ ...(data as Row), id: 1 }] },
        columns: [
          { key: "load_minutes", label: "Asked (min)", kind: "quantity", render: (row) => quantity(row.load_minutes as string, 0) },
          { key: "available_minutes", label: "It works (min)", kind: "quantity", render: (row) => quantity(row.available_minutes as string, 0) },
          { key: "spare_minutes", label: "Spare (min)", kind: "quantity", render: (row) => quantity(row.spare_minutes as string, 0) },
          { key: "utilisation_percent", label: "Loaded", kind: "quantity",
            render: (row) => (row.utilisation_percent === null ? "" : `${quantity(row.utilisation_percent as string, 2)}%`) },
          { key: "unscheduled_minutes", label: "Queued with no date (min)", kind: "quantity", render: (row) => quantity(row.unscheduled_minutes as string, 0) },
          { key: "runs", label: "Runs", render: (row) => ((row.runs as string[]) ?? []).join(", ") },
        ],
      }]}
    />
  );
}
