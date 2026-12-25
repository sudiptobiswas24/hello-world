import { dateTime } from "../../lib/format";
import type { PanelDef } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };

/**
 * Every photo check the run's steps ask (L11), taken or still due, read off photo_checks.checks_of: the run is not
 * closed until none is due. A taken one opens its photo.
 */
export const PHOTO_CHECKS: PanelDef = {
  title: "Photo checks", permission: "manufacturing.view_photocheck", endpoint: "", query: () => ({}),
  read: { path: (record) => `/api/manufacturing/photo-checks/due/?work_order=${String(record.id)}`,
    rows: (data) => (data as Row[]).map((row, index) => ({ ...row, id: Number(row.photo ?? -1 - index) })) },
  href: (row) => (row.photo ? `/production/photo-checks/${String(row.photo)}` : ""),
  columns: [
    { key: "step", label: "Step", width: "10rem" },
    { key: "check", label: "Check" },
    { key: "state", label: "State", width: "7rem", render: (row: Row) => (row.state === "taken" ? "Taken" : "Due") },
    { key: "taken_by_name", label: "Taken by", width: "13rem" },
    { key: "taken_at", label: "At", width: "11rem", render: (row: Row) => (row.taken_at ? dateTime(row.taken_at as string) : "") },
  ],
};
