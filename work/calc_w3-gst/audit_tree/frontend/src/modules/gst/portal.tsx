import { dateTime } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import type { PanelDef } from "../../views/RecordScreen";

type Row = Record<string, unknown> & { id: number };

/** How a document went to the portal, in words: through the GSP, by hand, or not yet (gst.portal.way). */
export const wayLabel = (row: Record<string, unknown>) =>
  row.way === "portal" ? "Through the GSP" : row.way === "hand" ? "By hand on the portal" : "Not yet";

/** Whether the screen offers the GSP's actions: one is set up, and the document did not go by hand. */
export const throughTheGsp = (row: Record<string, unknown>) => Boolean(row.gsp) && row.way !== "hand";

/** Whether it offers the hand path: the document did not go through the GSP. */
export const byHand = (row: Record<string, unknown>) => row.way !== "portal";

const codes = (row: Row) =>
  ((row.codes as { code?: string; message?: string }[] | undefined) ?? [])
    .map((code) => `${code.code ?? ""} ${code.message ?? ""}`.trim()).join("; ") || "—";

const EXCHANGE_COLUMNS: Column<Row>[] = [
  { key: "sent_at", label: "Sent", width: "10rem", render: (row) => (row.sent_at ? dateTime(String(row.sent_at)) : "—") },
  { key: "operation_label", label: "What was asked", width: "14rem" },
  { key: "outcome_label", label: "What came back", width: "12rem" },
  { key: "codes", label: "Portal's codes", width: "14rem", render: codes },
  { key: "words", label: "In words" },
];

/** Every request the GSP carried for this document and what came back, as kept: a refusal's codes and words beside it. */
export function exchangesPanel(permission: string): PanelDef {
  return {
    title: "What went to the portal", permission, endpoint: "", query: () => ({}),
    rows: (record) => (record.exchanges as Row[] | undefined) ?? [],
    columns: EXCHANGE_COLUMNS,
  };
}
