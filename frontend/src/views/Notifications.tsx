import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { list } from "../api/client";
import { useAct } from "../api/hooks";
import { dateTime } from "../lib/format";
import { ErrorPanel } from "../shell/ErrorPanel";
import { NOTICES, type Notice } from "../shell/Bell";
import { t } from "../lib/i18n";

/**
 * Everything the system has told this person, newest first: open one (it is marked read), mark it read or unread
 * again, put it away, or mark them all read. Each person's own; nobody reads another's.
 */
export default function Notifications() {
  const act = useAct<unknown>();
  const notices = useQuery({
    queryKey: ["list", NOTICES, { page_size: 200 }],
    queryFn: async ({ signal }) => list<Notice>(NOTICES, { page_size: 200 }, signal),
  });
  const rows = notices.data?.rows ?? [];
  const unread = rows.filter((row) => !row.read).length;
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
    </section>
  );
}
