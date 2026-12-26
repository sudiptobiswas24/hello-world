import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { list } from "../api/client";
import { useAct } from "../api/hooks";
import { count, dateTime } from "../lib/format";
import { ErrorPanel } from "../shell/ErrorPanel";
import { NOTICES, type Notice } from "../shell/Bell";
import { t } from "../lib/i18n";

/** Notifications a page: older ones are a page further on, never out of reach (O859). */
export const PAGE = 50;

/**
 * Everything the system has told this person, newest first, a page at a time: open one (it is marked read), mark it
 * read or unread again, put it away, or mark them all read. Each person's own; nobody reads another's. It read the
 * newest 200 alone, so after some weeks of morning checks the older could not be reached (O859).
 */
export default function Notifications() {
  const act = useAct<unknown>();
  const [page, setPage] = useState(1);
  const notices = useQuery({
    queryKey: ["list", NOTICES, { page, page_size: PAGE }],
    queryFn: async ({ signal }) => list<Notice>(NOTICES, { page, page_size: PAGE }, signal),
    placeholderData: keepPreviousData,
  });
  const unreadCount = useQuery({
    queryKey: ["list", NOTICES, "unread"],
    queryFn: async ({ signal }) => list<Notice>(NOTICES, { unread: "true", page_size: 1 }, signal),
  });
  const rows = notices.data?.rows ?? [];
  const total = notices.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const unread = unreadCount.data?.total ?? rows.filter((row) => !row.read).length;
  return (
    <section className="list notifications">
      <header className="list-head">
        <h1>{t("Notifications")}</h1>
        {unread > 0 && (
          <button type="button" className="btn" disabled={act.pending}
            onClick={() => void act.run("POST", `${NOTICES}read-all/`, undefined, { done: "Every notification marked read" })}>
            Mark all read
          </button>
        )}
      </header>
      {notices.isError ? <ErrorPanel error={notices.error} retry={() => void notices.refetch()} />
        : notices.isPending ? <p className="muted">…</p>
        : rows.length === 0 ? <div className="empty"><p>Nothing yet. What falls due for you each morning is told here.</p></div>
        : (
          <ul className="notices">
            {rows.map((row) => (
              <li key={row.id} className={row.read ? "read" : "unread"} aria-label={`${row.read ? "Read" : "Unread"}: ${row.text}`}>
                {row.link
                  ? <Link to={row.link} onClick={() => { if (!row.read) void act.run("POST", `${NOTICES}${row.id}/read/`); }}>{row.text}</Link>
                  : <span>{row.text}</span>}
                <small>{dateTime(row.created_at)}</small>
                {row.read
                  ? <button type="button" className="btn" disabled={act.pending}
                    onClick={() => void act.run("DELETE", `${NOTICES}${row.id}/read/`, undefined, { done: "Marked unread" })}>Mark unread</button>
                  : <button type="button" className="btn" disabled={act.pending}
                    onClick={() => void act.run("POST", `${NOTICES}${row.id}/read/`, undefined, { done: "Marked read" })}>Mark read</button>}
                <button type="button" className="btn" disabled={act.pending}
                  onClick={() => void act.run("DELETE", `${NOTICES}${row.id}/`, undefined, { done: "Put away" })}>Put away</button>
              </li>
            ))}
          </ul>
        )}
      {total > PAGE && (
        <nav className="pager" aria-label={t("Pages")}>
          <button type="button" className="btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t("Newer")}</button>
          <span>{t("{first}–{last} of {total}", { first: count((page - 1) * PAGE + 1), last: count(Math.min(page * PAGE, total)), total: count(total) })}</span>
          <button type="button" className="btn" disabled={page >= pages} onClick={() => setPage(page + 1)}>{t("Older")}</button>
        </nav>
      )}
    </section>
  );
}
