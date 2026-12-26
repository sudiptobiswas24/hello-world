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
  const field = fields.find((one) => one.key === key) ?? fields[0];
  if (!field) return null;
  const sent = (): unknown => {
    if (value === "") return field.kind === "text" ? "" : null;
    if (field.kind === "bool") return value === "true";
    if (field.kind === "ref") return Number(value);
    return value;
  };
  const set = async () => {
    const names = new Map(chosen.map((row) => [Number(row.id), rowName(row)]));
    const outcome = await act.run("POST", BULK, { endpoint, ids: chosen.map((row) => Number(row.id)), field: field.key, value: sent() }, {
      done: (result) => result.refused.length
        ? t("{changed} changed, {refused} refused", { changed: count(result.changed.length), refused: count(result.refused.length) })
        : t("{changed} changed", { changed: count(result.changed.length) }),
    });
    if (outcome.ok) {
      setRefused(outcome.data.refused.map((row) => ({ name: names.get(row.id) ?? `#${row.id}`, words: row.words })));
      onDone(outcome.data.changed);
    }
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
      {refused.length > 0 && (
        <div className="bulk-refused" role="status">
          <strong>{t("Refused, and left as they were:")}</strong>
          <ul>{refused.map((row) => <li key={row.name}>{row.name}: {row.words.join(" ")}</li>)}</ul>
        </div>
      )}
    </div>
  );
}
