import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { ApiError, get, list, type Page, type Query } from "../api/client";
import { useAct } from "../api/hooks";
import { csvText, downloadCsv } from "../lib/csv";
import { asText, MOST_ROWS, sheetOf } from "../lib/excel";
import { count, date, money, quantity } from "../lib/format";
import { useAccess } from "../auth/me";
import { ErrorPanel } from "../shell/ErrorPanel";
import { BULK, BulkBar, rowName, type BulkField } from "./BulkBar";
import { Grouped } from "./Grouped";
import { useExcel } from "./useExcel";
import { t } from "../lib/i18n";

export type Kind = "text" | "money" | "quantity" | "date" | "status";

export interface Column<T> {
  key: string;
  label: string;
  kind?: Kind;
  /** The ?ordering= field, when the server offers to sort by this column. */
  sort?: string;
  render?: (row: T) => ReactNode;
  width?: string;
}

/** A ready-made narrowing: one click sets these parameters. */
export interface Facet {
  label: string;
  params: Record<string, string>;
}

export interface ListViewProps<T> {
  title: string;
  endpoint: string;
  columns: Column<T>[];
  facets?: Facet[];
  rowKey?: (row: T) => string | number;
  rowHref?: (row: T) => string;
  searchHint?: string;
  /** Fixed parameters every page is asked with (?role_assignments__role=customer). */
  fixed?: Record<string, string>;
  /** "8 invoices" from the count. */
  noun: [string, string];
  /** A "New" button for whoever holds the permission. */
  create?: { href: string; permission: string };
  /** A run over many records (send the reminders now due), asked first in words. */
  actions?: ListAction[];
  /** Under "No … yet.": how the first rows come, where it is not by New on this screen. */
  emptyHint?: ReactNode;
}

export interface ListAction {
  label: string;
  permission: string;
  /** Where it posts. */
  path: string;
  confirm: string;
  done: string | ((result: unknown) => string);
}

const SIZES = [50, 100, 200];
// Not narrowings: where in the list one is, and how it is looked at. "group" is what it is grouped by, "then" the
// second field it is crossed with, "show" the figure a crossed table or a chart shows, "chart" bars or a line.
const RESERVED = new Set(["q", "page", "size", "ordering", "group", "then", "show", "chart"]);
const SAVED = "/api/core/saved-filters/";

interface SavedRow { id: number; name: string; query: Record<string, string>; shared_with: string | null; kept_by: string; mine: boolean }

/** What one narrowing reads as: "Customer: Acme", "From: 01 Mar 2026". */
export function described(key: string, value: string, labels: Record<string, string>, sample: Record<string, unknown> | undefined) {
  const label = key === "from" ? "From" : key === "to" ? "To"
    : labels[key] ?? key.replace(/__/g, " ").replace(/_/g, " ").replace(/^./, (first) => first.toUpperCase());
  const named = sample?.[`${key}_name`];
  const shown = key === "from" || key === "to" ? date(value)
    : value === "true" ? "Yes" : value === "false" ? "No"
    : typeof named === "string" && named ? named
    : /^\d+$/.test(value) ? `#${value}` : value;
  return `${label}: ${shown}`;
}

/**
 * How the list is narrowed now, each removable, with a way back to all of
 * it; and the kept views of this list, opened with a click: the person's
 * own, kept from what is on the screen and shared, if they say so, with a
 * role they hold; and those others shared with one of theirs, named with
 * who kept them, which only their keeper stops sharing or forgets. A list
 * narrowed from another page (a customer's orders) says so, rather than
 * looking like the whole list.
 */
function Narrowing({ endpoint, loose, sample, filtered, keepable, onRemove }: {
  endpoint: string;
  loose: [string, string][];
  sample: Record<string, unknown> | undefined;
  filtered: boolean;
  keepable: boolean;
  onRemove: (key: string) => void;
}) {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const act = useAct<unknown>();
  const labelsQuery = useQuery({
    queryKey: ["reference", "summary-labels", endpoint],
    queryFn: async ({ signal }) => {
      const reply = await get<{ by?: { key: string; label: string }[] }>("/api/web/summary/", { endpoint }, signal);
      return Object.fromEntries((reply.by ?? []).map((entry) => [entry.key, entry.label]));
    },
    enabled: loose.length > 0,
    staleTime: Infinity,
  });
  const saved = useQuery({
    queryKey: ["list", SAVED, { screen: location.pathname }],
    queryFn: async ({ signal }) => (await list<SavedRow>(SAVED, { screen: location.pathname, page_size: 200 }, signal)).rows,
    staleTime: 60_000,
  });
  const { me } = useAccess();
  const [naming, setNaming] = useState<string | null>(null);
  const [sharing, setSharing] = useState("");
  const keep = async () => {
    const query = Object.fromEntries([...params.entries()].filter(([key]) => key !== "page"));
    const outcome = await act.run("POST", SAVED, { screen: location.pathname, name: naming, query, shared_with: sharing || null },
      { done: sharing ? `View kept and shared with ${sharing}` : "View kept" });
    if (outcome.ok) {
      setNaming(null);
      setSharing("");
    }
  };
  const labels = labelsQuery.data ?? {};
  const views = saved.data ?? [];
  if (!filtered && views.length === 0) return null;
  return (
    <div className="narrowing" role="group" aria-label={t("How the list is narrowed")}>
      {loose.map(([key, value]) => (
        <span key={key} className="facet on chip">
          {described(key, value, labels, sample)}
          <button type="button" aria-label={`Stop narrowing by ${key}`} onClick={() => onRemove(key)}>×</button>
        </span>
      ))}
      {filtered && (
        <button type="button" className="facet clear" onClick={() => setParams(new URLSearchParams())}>{t("Clear")}</button>
      )}
      {views.map((view) => view.mine ? (
        <span key={view.id} className="facet saved">
          <button type="button" className="link" onClick={() => setParams(new URLSearchParams(view.query))}>★ {view.name}</button>
          {view.shared_with && (
            <>
              <small>shared with {view.shared_with}</small>
              <button type="button" className="link" aria-label={`Stop sharing the view ${view.name}`}
                onClick={() => void act.run("PATCH", `${SAVED}${view.id}/`, { shared_with: null }, { done: "View no longer shared" })}>
                Stop sharing
              </button>
            </>
          )}
          <button type="button" aria-label={`Forget the view ${view.name}`}
            onClick={() => void act.run("DELETE", `${SAVED}${view.id}/`, undefined, { done: "View forgotten" })}>×</button>
        </span>
      ) : (
        <span key={view.id} className="facet saved shared">
          <button type="button" className="link" onClick={() => setParams(new URLSearchParams(view.query))}>☆ {view.name}</button>
          <small>from {view.kept_by}</small>
        </span>
      ))}
      {keepable && naming === null && (
        <button type="button" className="facet" onClick={() => setNaming("")}>{t("Keep this view")}</button>
      )}
      {naming !== null && (
        <form className="keep-view" onSubmit={(event) => { event.preventDefault(); void keep(); }}>
          <input aria-label="Name of the view" value={naming} autoFocus placeholder="Unpaid over 60 days"
            onChange={(event) => setNaming(event.target.value)} />
          {me.roles.length > 0 && (
            <select aria-label="Share with" value={sharing} onChange={(event) => setSharing(event.target.value)}>
              <option value="">{t("Only me")}</option>
              {me.roles.map((role) => <option key={role} value={role}>Everyone in {role}</option>)}
            </select>
          )}
          <button type="submit" className="btn primary" disabled={act.pending || !naming.trim()}>{t("Keep")}</button>
          <button type="button" className="btn" onClick={() => setNaming(null)}>{t("Cancel")}</button>
        </form>
      )}
    </div>
  );
}

export function cell<T>(column: Column<T>, row: T): ReactNode {
  if (column.render) return column.render(row);
  const value = (row as Record<string, unknown>)[column.key];
  switch (column.kind) {
    case "money": {
      // A document in a currency that is not the base names it (O611): a USD invoice's total among rupee ones
      // read as rupees. Only the trading documents send `foreign_currency`, and their amounts are all in it.
      const foreign = (row as Record<string, unknown>).foreign_currency;
      return foreign ? `${money(value as string)} ${String(foreign)}` : money(value as string);
    }
    case "quantity":
      return quantity(value as string);
    case "date":
      return date(value as string);
    case "status":
      return value ? <span className={`pill pill-${String(value)}`}>{String(value).replace(/_/g, " ")}</span> : "";
    default:
      return value === null || value === undefined ? "" : String(value);
  }
}

/**
 * A list of documents as the server pages it: search, ready-made
 * narrowings, sorting where the server offers it, and a pager that knows
 * the true count.
 *
 * Everything that shapes the list lives in the address, so Back, a
 * refresh and a link sent to a colleague all show the same rows. Typing
 * waits a quarter second before asking; the page being replaced stays
 * on screen until the new one arrives, and the next page is fetched
 * ahead so paging forward is immediate.
 */
export function ListView<T>(props: ListViewProps<T>) {
  const { title, endpoint, columns, facets = [], rowKey, rowHref, searchHint, fixed, noun, create, actions = [], emptyHint } = props;
  const { can } = useAccess();
  const act = useAct<unknown>();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const searchBox = useRef<HTMLInputElement>(null);

  const q = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const size = SIZES.includes(Number(params.get("size"))) ? Number(params.get("size")) : 50;
  const ordering = params.get("ordering") ?? "";
  const narrowing: Record<string, string> = {};
  params.forEach((value, key) => {
    if (!RESERVED.has(key)) narrowing[key] = value;
  });

  const [typed, setTyped] = useState(q);
  const groupParam = params.get("group");
  const grouping = groupParam !== null;
  useEffect(() => setTyped(q), [q]);
  useEffect(() => {
    if (typed === q) return;
    const timer = window.setTimeout(() => {
      setParams((current) => {
        const next = new URLSearchParams(current);
        if (typed) next.set("q", typed);
        else next.delete("q");
        next.delete("page");
        return next;
      }, { replace: true });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [typed, q, setParams]);

  const query: Query = useMemo(
    () => ({ ...fixed, ...narrowing, search: q, page, page_size: size, ordering }),
    // narrowing is rebuilt each render; what it holds is in params.
    [fixed, params.toString()],
  );
  const key = ["list", endpoint, query];
  const result = useQuery<Page<T>, ApiError>({
    queryKey: key,
    queryFn: ({ signal }) => list<T>(endpoint, query, signal),
    placeholderData: keepPreviousData,
    staleTime: 15_000,
  });

  // A page past the end (a link kept while the list shrank) is not an
  // error to show: go to the first page and let the pager say how many.
  useEffect(() => {
    if (result.error?.status === 404 && page > 1) {
      setParams((current) => {
        const next = new URLSearchParams(current);
        next.delete("page");
        return next;
      }, { replace: true });
    }
  }, [result.error, page, setParams]);

  // The fields this list lets the person set on many rows at once (apps/core/settable.py, apps/web/bulk.py): none for
  // most lists, and none for whoever may not change one of its records.
  const bulk = useQuery({
    queryKey: ["reference", "bulk-fields", endpoint],
    queryFn: async ({ signal }) => (await get<{ fields: BulkField[] }>(BULK, { endpoint }, signal)).fields,
    staleTime: Infinity,
  });
  const bulkFields = bulk.data ?? [];
  const [chosen, setChosen] = useState<Map<number, T>>(() => new Map());
  // Chosen rows are the rows on show: another page, search or narrowing chooses afresh.
  useEffect(() => setChosen(new Map()), [params.toString()]);
  const total = result.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / size));
  useEffect(() => {
    if (!result.data || page >= pages) return;
    const ahead = { ...query, page: page + 1 };
    void queryClient.prefetchQuery({
      queryKey: ["list", endpoint, ahead],
      queryFn: ({ signal }) => list<T>(endpoint, ahead, signal),
      staleTime: 15_000,
    });
  }, [result.data, page, pages, query, endpoint, queryClient]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);
      if (event.key === "/" && !typing) {
        event.preventDefault();
        searchBox.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const set = (changes: Record<string, string | null>) =>
    setParams((current) => {
      const next = new URLSearchParams(current);
      for (const [name, value] of Object.entries(changes)) {
        if (value === null || value === "") next.delete(name);
        else next.set(name, value);
      }
      if (!("page" in changes)) next.delete("page");
      return next;
    });

  const facetOn = (facet: Facet) => Object.entries(facet.params).every(([k, v]) => params.get(k) === v);
  const toggleFacet = (facet: Facet) => {
    const on = facetOn(facet);
    set(Object.fromEntries(Object.entries(facet.params).map(([k, v]) => [k, on ? null : v])));
  };

  const sortBy = (column: Column<T>) => {
    if (!column.sort) return;
    const next = ordering === column.sort ? `-${column.sort}` : ordering === `-${column.sort}` ? null : column.sort;
    set({ ordering: next });
  };

  const first = total === 0 ? 0 : (page - 1) * size + 1;
  const last = Math.min(page * size, total);
  const rows = result.data?.rows ?? [];
  const choosing = bulkFields.length > 0 && !grouping;
  const idOf = (row: T) => Number((row as Record<string, unknown>).id);
  const everyChosen = rows.length > 0 && rows.every((row) => chosen.has(idOf(row)));
  const choose = (row: T, on: boolean) => setChosen((was) => {
    const next = new Map(was);
    if (on) next.set(idOf(row), row);
    else next.delete(idOf(row));
    return next;
  });
  const filtered = Boolean(q) || Object.keys(narrowing).length > 0;
  // A narrowing a facet already shows as on is not said twice.
  const shownByFacets = new Set(facets.filter((facet) => facetOn(facet)).flatMap((facet) => Object.keys(facet.params)));
  const loose = Object.entries(narrowing).filter(([key]) => !shownByFacets.has(key));
  // Every row the list would show, page after page, as a file: what the
  // screen shows and nothing it does not.
  const [exporting, setExporting] = useState(false);
  const everyRow = async () => {
    const all: T[] = [];
    for (let next = 1; ; next += 1) {
      const got = await list<T>(endpoint, { ...query, page: next, page_size: 500 });
      all.push(...got.rows);
      if (all.length >= got.total || got.rows.length === 0) break;
    }
    return all;
  };
  const exportAll = async () => {
    setExporting(true);
    try {
      downloadCsv(title, csvText(columns, (await everyRow()) as unknown as Record<string, unknown>[]));
    } finally {
      setExporting(false);
    }
  };
  // The same rows as a workbook (lib/excel, apps/web/export.py): figures as numbers, days as dates, and how the
  // list was narrowed said on its About sheet. The server reads the list again as the person before it writes.
  const excel = useExcel();
  const narrowedAs = () => {
    const labels = queryClient.getQueryData<Record<string, string>>(["reference", "summary-labels", endpoint]) ?? {};
    return [
      ...(q ? [`Search: ${q}`] : []),
      ...facets.filter((facet) => facetOn(facet)).map((facet) => facet.label),
      ...loose.map(([name, value]) => described(name, value, labels, rows[0] as Record<string, unknown> | undefined)),
    ];
  };
  const exportExcel = () => void excel.run(async () => {
    if (total > MOST_ROWS) return `${count(total)} ${noun[1]} is more than one download holds (${count(MOST_ROWS)}); narrow the list first.`;
    const all = await everyRow();
    const sheet = sheetOf(columns, all);
    return { endpoint, query: asText({ ...fixed, ...narrowing, search: q, ordering }), title,
      columns: sheet.columns, rows: sheet.rows, ids: all.map((row) => (row as Record<string, unknown>).id),
      narrowing: narrowedAs(), notes: sheet.notes };
  });

  return (
    <section className="list" aria-busy={result.isFetching}>
      <header className="list-head">
        <h1>{title}</h1>
        {create && can(create.permission) && (
          <Link className="btn primary" to={create.href}>{t("New")}</Link>
        )}
        {actions.filter((action) => can(action.permission)).map((action) => (
          <button key={action.label} type="button" className="btn" disabled={act.pending} onClick={() => {
            if (!window.confirm(action.confirm)) return;
            void act.run("POST", action.path, {}, { done: action.done });
          }}>{action.label}</button>
        ))}
        {total > 0 && (
          <button type="button" className="btn" disabled={exporting} onClick={() => void exportAll()}>{t("CSV")}</button>
        )}
        {total > 0 && (
          <button type="button" className="btn" disabled={excel.busy} onClick={exportExcel}>{t("Excel")}</button>
        )}
        {total > 0 && (
          <button type="button" className="btn" aria-pressed={grouping}
            onClick={() => set(grouping ? { group: null, then: null, show: null, chart: null } : { group: "*" })}>{t("Group")}</button>
        )}
        <div className="search">
          <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5" /><path d="m13 13 4 4" /></svg>
          <input
            ref={searchBox}
            type="search"
            value={typed}
            placeholder={searchHint ?? t("Search")}
            aria-label={t("Search {list}", { list: title.toLowerCase() })}
            onChange={(event) => setTyped(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") setTyped("");
            }}
          />
          <kbd title={t("Press / to search")}>/</kbd>
        </div>
        <nav className="pager" aria-label={t("Pages")}>
          <span className="count">
            {result.isPending ? "…" : total === 0 ? `No ${noun[1]}` : `${count(first)}–${count(last)} of ${count(total)}`}
          </span>
          <button type="button" aria-label={t("Previous page")} disabled={page <= 1} onClick={() => set({ page: String(page - 1) })}>‹</button>
          <button type="button" aria-label={t("Next page")} disabled={page >= pages} onClick={() => set({ page: String(page + 1) })}>›</button>
          <select aria-label={t("Rows a page")} value={size} onChange={(event) => set({ size: event.target.value })}>
            {SIZES.map((option) => <option key={option} value={option}>{t("{n} a page", { n: option })}</option>)}
          </select>
        </nav>
      </header>
      {facets.length > 0 && (
        <div className="facets" role="group" aria-label={t("Narrow the list")}>
          {facets.map((facet) => (
            <button
              key={facet.label}
              type="button"
              className={facetOn(facet) ? "facet on" : "facet"}
              aria-pressed={facetOn(facet)}
              onClick={() => toggleFacet(facet)}
            >
              {facet.label}
            </button>
          ))}
        </div>
      )}
      <Narrowing endpoint={endpoint} loose={loose} sample={rows[0] as Record<string, unknown> | undefined} filtered={filtered}
        keepable={filtered || grouping} onRemove={(name) => set({ [name]: null })} />
      {grouping && (
        <Grouped title={title} endpoint={endpoint} narrowing={{ ...fixed, ...narrowing, search: q }}
          by={groupParam && groupParam !== "*" ? groupParam : ""} then={params.get("then") ?? ""}
          show={params.get("show") ?? ""} chart={params.get("chart") ?? ""}
          figures={columns.filter((column) => column.kind === "money" || column.kind === "quantity")
            .map((column) => ({ key: column.key, label: column.label }))}
          narrowedAs={narrowedAs} onChange={set}
          onDrill={(changes) => set({ ...changes, group: null, then: null, show: null, chart: null })} />
      )}
      {choosing && chosen.size > 0 && (
        <BulkBar endpoint={endpoint} fields={bulkFields} chosen={[...chosen.values()] as Record<string, unknown>[]}
          onDone={(changed) => setChosen((was) => new Map([...was].filter(([id]) => !changed.includes(id))))} />
      )}
      <div className={result.isFetching && !result.isPending ? "progress on" : "progress"} />
      {result.isError ? (
        <ErrorPanel error={result.error} retry={() => void result.refetch()} />
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                {choosing && (
                  <th scope="col" className="k-choose">
                    <input type="checkbox" aria-label={t("Choose every row on this page")} checked={everyChosen}
                      onChange={(event) => setChosen(event.target.checked ? new Map(rows.map((row) => [idOf(row), row])) : new Map())} />
                  </th>
                )}
                {columns.map((column) => {
                  const direction = ordering === column.sort ? "ascending" : ordering === `-${column.sort}` ? "descending" : "none";
                  return (
                    <th
                      key={column.key}
                      scope="col"
                      className={`k-${column.kind ?? "text"}${column.sort ? " sortable" : ""}`}
                      style={column.width ? { width: column.width } : undefined}
                      aria-sort={column.sort ? direction : undefined}
                    >
                      {column.sort ? (
                        <button type="button" onClick={() => sortBy(column)}>
                          {column.label}
                          <span className={`arrow ${direction}`} aria-hidden="true" />
                        </button>
                      ) : column.label}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {result.isPending
                ? Array.from({ length: 8 }, (_, i) => (
                    <tr key={i} className="skeleton">
                      {choosing && <td />}
                      {columns.map((column) => <td key={column.key}><span /></td>)}
                    </tr>
                  ))
                : rows.map((row, index) => {
                    const href = rowHref?.(row);
                    return (
                      <tr
                        key={rowKey ? rowKey(row) : index}
                        className={href ? "link" : undefined}
                        onClick={(event) => {
                          if (!href || (event.target as HTMLElement).closest("a,button,input,label")) return;
                          if (event.metaKey || event.ctrlKey) window.open(`/app${href}`, "_blank", "noopener");
                          else navigate(href);
                        }}
                      >
                        {choosing && (
                          <td className="k-choose">
                            <input type="checkbox" aria-label={t("Choose {name}", { name: rowName(row as Record<string, unknown>) })}
                              checked={chosen.has(idOf(row))} onChange={(event) => choose(row, event.target.checked)} />
                          </td>
                        )}
                        {columns.map((column, i) => (
                          <td key={column.key} className={`k-${column.kind ?? "text"}`}>
                            {i === 0 && href ? <Link to={href}>{cell(column, row)}</Link> : cell(column, row)}
                          </td>
                        ))}
                      </tr>
                    );
                  })}
            </tbody>
          </table>
          {!result.isPending && rows.length === 0 && (
            <div className="empty">
              {filtered ? (
                <>
                  <p>No {noun[1]} match{q ? <> “{q}”</> : " these filters"}.</p>
                  <button type="button" onClick={() => setParams(new URLSearchParams())}>Show all {noun[1]}</button>
                </>
              ) : (
                <>
                  <p>{t("No {things} yet.", { things: noun[1] })}</p>
                  {emptyHint && <p className="muted">{emptyHint}</p>}
                </>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
