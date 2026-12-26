import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { list, request } from "../api/client";
import { useAct } from "../api/hooks";
import { count, dateTime } from "../lib/format";
import { t } from "../lib/i18n";

export interface Notice { id: number; text: string; link: string; created_at: string; read: boolean }

export const NOTICES = "/api/core/notifications/";
// Asked every minute while the page is open: as the session clock's own check, not a sign the person is there, so
// it never keeps an idle session open (apps/core/session_limits.py).
const EVERY = 60_000;

/**
 * The bell in the top bar: how many notifications this person has not read (apps/core/notifications.py), and the
 * latest of them a click away. Opening one goes where it is about and marks it read.
 */
export function Bell() {
  const [open, setOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const act = useAct<unknown>();
  const unread = useQuery({
    queryKey: ["bell", "unread"],
    queryFn: async () => (await request<{ count: number }>(`${NOTICES}unread/`, { check: true })).data.count,
    refetchInterval: EVERY,
  });
  const latest = useQuery({
    queryKey: ["bell", "latest"],
    queryFn: async ({ signal }) => (await list<Notice>(NOTICES, { unread: "true", page_size: 8 }, signal)).rows,
    enabled: open,
  });
  useEffect(() => setOpen(false), [location.pathname]);
  const waiting = unread.data ?? 0;
  const opened = async (notice: Notice) => {
    await act.run("POST", `${NOTICES}${notice.id}/read/`);
    setOpen(false);
    if (notice.link) navigate(notice.link);
  };
  return (
    <div className="bell">
      <button type="button" className="bell-button" aria-haspopup="dialog" aria-expanded={open}
        aria-label={waiting ? t("Notifications, {n} unread", { n: count(waiting) }) : t("Notifications")} onClick={() => setOpen((was) => !was)}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2a5 5 0 0 0-5 5v3l-2 3h14l-2-3V7a5 5 0 0 0-5-5Zm-2 13a2 2 0 0 0 4 0" /></svg>
        {waiting > 0 && <span className="badge" aria-hidden="true">{waiting > 99 ? "99+" : count(waiting)}</span>}
      </button>
      {open && (
        <div className="bell-panel" role="dialog" aria-label={t("Notifications")}>
          <header>
            <strong>{t("Notifications")}</strong>
            {waiting > 0 && (
              <button type="button" className="link" disabled={act.pending}
                onClick={() => void act.run("POST", `${NOTICES}read-all/`, undefined, { done: t("Every notification marked read") })}>
                {t("Mark all read")}
              </button>
            )}
          </header>
          {latest.isPending ? <p className="muted">…</p>
            : (latest.data ?? []).length === 0 ? <p className="muted">{t("Nothing new.")}</p>
            : (
              <ul>
                {(latest.data ?? []).map((notice) => (
                  <li key={notice.id}>
                    <button type="button" className="link" onClick={() => void opened(notice)}>{notice.text}</button>
                    <small>{dateTime(notice.created_at)}</small>
                  </li>
                ))}
              </ul>
            )}
          <footer><Link to="/notifications">{t("Every notification")}</Link></footer>
        </div>
      )}
    </div>
  );
}
