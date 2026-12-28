import { useEffect, useState } from "react";
import { useLocation } from "react-router";

import { lastActive, request } from "../api/client";
import { forgetKeptDraft, keptDraft, RESTORE, setDraftOwner } from "../forms/useDraft";
import { t } from "../lib/i18n";

export interface SessionTimes {
  /** Signed out after this long with nothing done (apps/core/session_limits.py). */
  idle_seconds: number;
  /** And in any case this long after /api/core/me/ was read. */
  ends_in_seconds: number;
  /** What is left of the idle time as the server counts it. */
  idle_left_seconds?: number;
}

function warnBefore(idle: number): number {
  return Math.min(120, Math.floor(idle / 3));
}

function inWords(seconds: number): string {
  if (seconds >= 90) return t("{n} minutes", { n: Math.round(seconds / 60) });
  return t("{n} seconds", { n: Math.max(0, Math.round(seconds)) });
}

/**
 * Says before the session ends (L12): for want of use, with a button that
 * keeps it open, or at its twelve-hour limit, which nothing extends. What
 * is being typed is kept either way and offered back after signing in.
 */
export function SessionClock({ times }: { times?: SessionTimes }) {
  const [now, setNow] = useState(Date.now());
  const [read] = useState(Date.now());
  // When the server last saw the person, from any tab: asked with check, so asking keeps nothing open (review F6).
  const [serverSeen, setServerSeen] = useState(0);
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, []);
  const idle = times?.idle_seconds ?? 0;
  const seen = Math.max(lastActive(), serverSeen);
  const nearing = !!times && idle - (now - seen) / 1000 <= warnBefore(idle) + 1;
  useEffect(() => {
    if (!nearing) return;
    let gone = false;
    request<{ session?: SessionTimes }>("/api/core/me/", { check: true })
      .then(({ data }) => {
        const left = data.session?.idle_left_seconds;
        if (!gone && left !== undefined) setServerSeen(Date.now() - (idle - left) * 1000);
      })
      .catch(() => undefined);
    return () => { gone = true; };
  }, [nearing, idle]);
  if (!times) return null;
  const warn = warnBefore(times.idle_seconds);
  const idleLeft = times.idle_seconds - (now - seen) / 1000;
  const endLeft = times.ends_in_seconds - (now - read) / 1000;
  if (endLeft <= warn && endLeft < idleLeft) {
    return (
      <div className="session-warning" role="alert">
        {t("Your session reaches its twelve-hour limit in {left}. Sign in again then: what you are typing is kept.", { left: inWords(endLeft) })}
      </div>
    );
  }
  if (idleLeft > warn) return null;
  return (
    <div className="session-warning" role="alert">
      {idleLeft > 0
        ? t("You will be signed out in {left} for want of use.", { left: inWords(idleLeft) })
        : t("You were signed out for want of use. Your next step takes you to sign in; what you typed is kept.")}
      {idleLeft > 0 && (
        <button type="button" onClick={() => { void request("/api/core/me/").catch(() => undefined); setNow(Date.now()); }}>
          {t("Stay signed in")}
        </button>
      )}
    </div>
  );
}

/** What was typed here when the session ended, offered back after signing in again. */
export function DraftOffer({ login }: { login: number }) {
  // Kept and offered for this login only (review F4).
  setDraftOwner(login);
  // The router's path is under its basename (/app); what was kept is under the browser's own address.
  const location = useLocation();
  const [kept, setKept] = useState(() => keptDraft(window.location.pathname, login));
  useEffect(() => { setKept(keptDraft(window.location.pathname, login)); }, [location.pathname, login]);
  if (!kept) return null;
  const at = new Date(kept.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return (
    <div className="session-warning" role="status">
      {t("You were typing here when your session ended, at {at}.", { at })}
      <button type="button" onClick={() => { window.dispatchEvent(new Event(RESTORE)); setKept(null); }}>{t("Put it back")}</button>
      <button type="button" className="quiet" onClick={() => { forgetKeptDraft(window.location.pathname, login); setKept(null); }}>{t("Discard")}</button>
    </div>
  );
}
