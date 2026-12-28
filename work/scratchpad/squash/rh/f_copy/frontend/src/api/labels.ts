import { createContext, useSyncExternalStore } from "react";

import type { FieldErrors } from "./client";

/**
 * The form's own names for its boxes, for what a refusal's toast says (acct4, inv6). A toast named a box by the
 * server's key wherever the form had not passed its labels to the action ("Indent date:" where the box says "Date",
 * "Repair warehouse:" where it says "Out for repair at"), and only RecordScreen's save passed them. Now a toast finds
 * them without each form passing them:
 *
 * - a screen that knows its boxes by key gives their names to everything under it (FormLabels: RecordScreen does);
 * - a box showing a refusal beside it (Field) says which sentences it shows, under its own name (showBeside). A
 *   form shows a refusal by handing Field the very list of sentences the server's answer carried for that key
 *   (`errors={draft.errors.order_date}`), so the toast finds the box's name by that list.
 *
 * A key neither names is said as the server's key made readable (client.ts labelFor).
 */
export const FormLabels = createContext<Record<string, string>>({});

const shown = new Map<readonly string[], string>();
const listeners = new Set<() => void>();
let version = 0;

function told() {
  version += 1;
  for (const listener of listeners) listener();
}

/** A box shows `errors` under it as `label`: until the returned function is called, the toast names them so. */
export function showBeside(errors: readonly string[], label: string): () => void {
  const name = label.replace(/\s*\*$/, "");
  shown.set(errors, name);
  told();
  return () => {
    if (shown.get(errors) !== name) return;
    shown.delete(errors);
    told();
  };
}

/** The names of the boxes showing each of these keys' sentences now. */
export function labelsShown(fields: FieldErrors): Record<string, string> {
  const found: Record<string, string> = {};
  for (const [path, list] of Object.entries(fields)) {
    const label = shown.get(list);
    if (label !== undefined) found[path] = label;
  }
  return found;
}

/** Changes whenever a box starts or stops showing a refusal: a toast worded by labelsShown reads it again then. */
export function useLabelsShown(): number {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    () => version,
  );
}
