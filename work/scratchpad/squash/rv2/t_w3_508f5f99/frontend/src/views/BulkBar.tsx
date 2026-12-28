import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { list } from "../api/client";
import { useAct } from "../api/hooks";
import { useAccess } from "../auth/me";
import { count } from "../lib/format";
import { t } from "../lib/i18n";

/** A field a list lets a person set on many rows (apps/core/settable.py), as GET /api/web/bulk/ describes it. */
export interface BulkField {
  key: string;
  label: string;
  kind: "text" | "choice" | "ref" | "date" | "bool";
  required: boolean;
  choices?: [string, string][];
  ref?: { endpoint: string; permission: string; query?: Record<string, string> };
}

interface Outcome { field: string; changed: number[]; refused: { id: number; words: string[] }[] }

export const BULK = "/api/web/bulk/";
/** Rows a request takes (MOST_AT_ONCE in apps/web/bulk.py): a longer choice is sent in turns, its progress shown. */
export const MOST_AT_ONCE = 25;

/** What a row is called in the bar's words: its number, name or title, else its id. */
export function rowName(row: Record<string, unknown>): string {
  for (const key of ["number", "name", "summary", "title", "company_name", "username"]) {
    const value = row[key];
    if (typeof value === "string" && value) return value;
  }
  return `#${String(row.id)}`;
}

function labelOf(row: Record<string, unknown>): string {
  for (const key of ["name", "full_name", "username", "number", "code", "title"]) {
    const value = row[key];
    if (typeof value === "string" && value) return value;
  }
  return `#${String(row.id)}`;
}

function Value({ field, value, onChange }: { field: BulkField; value: string; onChange: (value: string) => void }) {
  const { can } = useAccess();
  const asked = { ...field.ref?.query, page_size: 200 };
  const refs = useQuery({
    queryKey: ["reference", field.ref?.endpoint ?? "", asked],
    queryFn: async ({ signal }) => (await list<Record<string, unknown>>(field.ref!.endpoint, asked, signal)).rows,
    enabled: field.kind === "ref" && Boolean(field.ref?.endpoint) && can(field.ref?.permission ?? ""),
    staleTime: 60_000,
  });
  const label = t("New value");
  switch (field.kind) {
    case "choice":
    case "bool":
    case "ref": {
      const options: [string, string][] = field.kind === "choice" ? field.choices ?? []
        : field.kind === "bool" ? [["true", t("Yes")], ["false", t("No")]]
        : (refs.data ?? []).map((row) => [String(row.id), labelOf(row)]);
      return (
        <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
          <option value="">{field.required ? t("Choose…") : t("Nothing")}</option>
          {options.map(([key, words]) => <option key={key} value={key}>{words}</option>)}
        </select>
      );
    }
    case "date":
      return <input type="date" aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} />;
    default:
      return <input aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} />;
  }
}

/**
 * The rows chosen on a list, and one field set on all of them (apps/web/bulk.py): each row as one edit of it, under
 * the same rights and refusals, so a posted record is refused and named here with why, and the rest are changed.
 */
export function BulkBar({ endpoint, fields, chosen, onDone }: {
  endpoint: string;
  fields: BulkField[];
  chosen: Record<string, unknown>[];
  onDone: (changed: number[]) => void;
}) {
  const act = useAct<Outcome>();
  const [key, setKey] = useState(fields[0]?.key ?? "");
  const [value, setValue] = useState("");
  const [refused, setRefused] = useState<{ name: string; words: string[] }[]>([]);
  // How far a choice sent in turns has got, and, where a turn failed, how many were left untried (O865).
  const [progress, setProgress] = useState<{ done: number; of: number; stopped: boolean } | null>(null);
  const field = fields.find((one) => one.key === key) ?? fields[0];
  if (!field) return null;
  const sent = (): unknown => {
    if (value === "") return field.kind === "text" ? "" : null;
    if (field.kind === "bool") return value === "true";
    if (field.kind === "ref") return Number(value);
    return value;
  };
  const said = (changed: number, refused: number) => refused
    ? t("{changed} changed, {refused} refused", { changed: count(changed), refused: count(refused) })
    : t("{changed} changed", { changed: count(changed) });
  const set = async () => {
    const names = new Map(chosen.map((row) => [Number(row.id), rowName(row)]));
    const ids = chosen.map((row) => Number(row.id));
    const changed: number[] = [];
    const turned: Outcome["refused"] = [];
    setRefused([]);
    setProgress({ done: 0, of: ids.length, stopped: false });
    for (let start = 0; start < ids.length; start += MOST_AT_ONCE) {
      const last = start + MOST_AT_ONCE >= ids.length;
      const outcome = await act.run("POST", BULK, { endpoint, ids: ids.slice(start, start + MOST_AT_ONCE), field: field.key, value: sent() }, {
        // The toast is worded before onDone runs, so the last turn's own answer is counted into it here.
        done: last ? (result) => said(changed.length + result.changed.length, turned.length + result.refused.length) : undefined,
        onDone: (result) => { changed.push(...result.changed); turned.push(...result.refused); },
      });
      if (!outcome.ok) {
        // Nothing of this turn or after it was changed by it: say how far it got, so nobody guesses which rows moved.
        setProgress({ done: start, of: ids.length, stopped: true });
        break;
      }
      setProgress({ done: Math.min(start + MOST_AT_ONCE, ids.length), of: ids.length, stopped: false });
    }
    setRefused(turned.map((row) => ({ name: names.get(row.id) ?? `#${row.id}`, words: row.words })));
    if (changed.length) onDone(changed);
  };
  return (
    <div className="bulk-bar" role="region" aria-label={t("Set a field on the chosen rows")}>
      <strong>{t("{n} chosen", { n: count(chosen.length) })}</strong>
      <select aria-label={t("Field to set")} value={field.key} onChange={(event) => { setKey(event.target.value); setValue(""); }}>
        {fields.map((one) => <option key={one.key} value={one.key}>{one.label}</option>)}
      </select>
      <Value key={field.key} field={field} value={value} onChange={setValue} />
      <button type="button" className="btn primary" disabled={act.pending || chosen.length === 0 || (field.required && value === "")}
        onClick={() => void set()}>{t("Set on {n}", { n: count(chosen.length) })}</button>
      {progress && progress.of > MOST_AT_ONCE && (
        <span className="bulk-progress" role="status">
          {progress.stopped
            ? t("Stopped after {done} of {n}: the rest were not tried, and stand as they were.", { done: count(progress.done), n: count(progress.of) })
            : t("{done} of {n} sent", { done: count(progress.done), n: count(progress.of) })}
        </span>
      )}
      {refused.length > 0 && (
        <div className="bulk-refused" role="status">
          <strong>{t("Refused, and left as they were:")}</strong>
          <ul>{refused.map((row) => <li key={row.name}>{row.name}: {row.words.join(" ")}</li>)}</ul>
        </div>
      )}
    </div>
  );
}
