import { dateTime, quantity } from "../../lib/format";
import type { PanelDef } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };

const blank = (value: unknown, places = 3) => (value === null || value === undefined ? "" : quantity(value as string, places));

/**
 * What the machines' counters say the run made (L25): each reading's movement in the machine's measure, in metres
 * for a loom, and in kilogrammes. Counted, not booked: it stands beside what the rolls and doffs weighed.
 */
export const COUNTED_AT_THE_MACHINES: PanelDef = {
  title: "Counted at the machines", permission: "manufacturing.view_counterreading",
  endpoint: "/api/manufacturing/counter-readings/",
  query: (record) => ({ work_order: String(record.id), voided_at__isnull: "true" }),
  href: (row) => `/plant/counter-readings/${String(row.id)}`,
  columns: [
    { key: "read_at", label: "Read at", width: "11rem", render: (row: Row) => dateTime(row.read_at as string) },
    { key: "machine_code", label: "Machine", width: "8rem" },
    { key: "moved", label: "Moved", kind: "quantity", width: "9rem",
      render: (row: Row) => `${blank(row.moved, 3)} ${row.kind === "picks" ? "picks" : "kg"}` },
    { key: "metres", label: "Metres", kind: "quantity", width: "8rem", render: (row: Row) => blank(row.metres, 2) },
    { key: "kg", label: "Kilogrammes", kind: "quantity", width: "9rem", render: (row: Row) => blank(row.kg, 3) },
  ],
};

/**
 * The counters' total for the run against what was weighed and booked off it (counters.counted_for): a loom whose
 * rolls weigh less than its picks made shows here the day it happens, not at the month's material variance.
 */
export const COUNTED_AGAINST_BOOKED: PanelDef = {
  title: "Counted against booked", permission: "manufacturing.view_counterreading", endpoint: "", query: () => ({}),
  read: {
    path: (record) => `/api/manufacturing/counter-readings/counted/?work_order=${String(record.id)}`,
    rows: (data) => [{ ...(data as Record<string, unknown>), id: 1 }],
  },
  columns: [
    { key: "readings", label: "Readings", kind: "quantity", width: "7rem", render: (row: Row) => quantity(String(row.readings), 0) },
    { key: "metres", label: "Counted (m)", kind: "quantity", width: "9rem", render: (row: Row) => blank(row.metres, 2) },
    { key: "kg", label: "Counted (kg)", kind: "quantity", width: "9rem", render: (row: Row) => blank(row.kg, 3) },
    { key: "booked", label: "Booked", kind: "quantity", width: "10rem",
      render: (row: Row) => `${blank(row.booked, 3)} ${String(row.booked_uom)}` },
    { key: "difference_kg", label: "Counted less booked (kg)", kind: "quantity", width: "12rem",
      render: (row: Row) => blank(row.difference_kg, 3) },
  ],
};
