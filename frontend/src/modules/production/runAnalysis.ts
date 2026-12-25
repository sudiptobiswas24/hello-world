import { quantity } from "../../lib/format";
import type { PanelDef } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };

/** A report's rows, which carry no id of their own. */
const numbered = (data: unknown): Row[] => (data as Record<string, unknown>[]).map((row, index) => ({ ...row, id: index + 1 }));

/** A difference with its sign: over the recipe reads +, under it -. */
const signed = (value: unknown) => {
  const shown = quantity(value as string);
  return shown && !shown.startsWith("-") && /[1-9]/.test(shown) ? `+${shown}` : shown;
};

/**
 * Kilo for kilo, what the run drew against what its recipe says the output booked so far should have taken
 * (WorkOrder.material_variance): the material it overran is here before it is money in the variance.
 */
export const MATERIAL_AGAINST_RECIPE: PanelDef = {
  title: "Material against the recipe", permission: "manufacturing.view_workorder", endpoint: "", query: () => ({}),
  read: { path: (record) => `/api/manufacturing/work-orders/${String(record.id)}/material-variance/`, rows: numbered },
  columns: [
    { key: "item", label: "Material", width: "10rem" },
    { key: "name", label: "Name" },
    { key: "expected", label: "Should have taken", kind: "quantity", width: "10rem", render: (row) => quantity(row.expected as string) },
    { key: "actual", label: "Took", kind: "quantity", width: "9rem", render: (row) => quantity(row.actual as string) },
    { key: "difference", label: "Over the recipe", kind: "quantity", width: "9rem", render: (row) => signed(row.difference) },
  ],
};

/** What the run's recipe expected back as waste against what was weighed (station_floor.waste_variance). */
export const WASTE_AGAINST_RECIPE: PanelDef = {
  title: "Waste against the recipe", permission: "manufacturing.view_workorder", endpoint: "", query: () => ({}),
  read: { path: (record) => `/api/manufacturing/work-orders/${String(record.id)}/waste/`, rows: numbered },
  columns: [
    { key: "item", label: "Comes back as" },
    { key: "expected", label: "Expected", kind: "quantity", width: "9rem", render: (row) => quantity(row.expected as string) },
    { key: "weighed", label: "Weighed", kind: "quantity", width: "9rem", render: (row) => quantity(row.weighed as string) },
    { key: "difference", label: "Difference", kind: "quantity", width: "9rem", render: (row) => signed(row.difference) },
  ],
};
