import { useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";

import { csrfToken } from "../api/client";
import { MODULES, offered, screenUrl } from "../app/registry";
import { useAccess } from "../auth/me";
import { CommandPalette, type Command } from "./CommandPalette";
import { paletteCommands } from "./commands";
import { Icon } from "./Icon";
import { ModuleTabs } from "./ModuleTabs";
import { forgetEveryKeptDraft } from "../forms/useDraft";
import { t } from "../lib/i18n";
import { HelpButton, screenAt } from "./Help";
import { LanguageChoice } from "./LanguageChoice";
import { keepCellsLabelled } from "../lib/cellLabels";
import { Bell } from "./Bell";
import { DraftOffer, SessionClock } from "./SessionClock";

function useOnline(): boolean {
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const up = () => setOnline(true);
    const down = () => setOnline(false);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, []);
  return online;
}

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase()).join("") || "?";
}

/**
 * The frame every screen sits in: the modules down the left, the
 * module's screens across the top, and Ctrl+K to jump anywhere.
 * Only what the person may read is offered.
 */
export function Shell() {
  const { me, can } = useAccess();
  const location = useLocation();
  const online = useOnline();
  const [palette, setPalette] = useState(false);
  const [menu, setMenu] = useState(false);
  const pane = useRef<HTMLElement>(null);

  const modules = useMemo(
    () =>
      MODULES.map((module) => ({ ...module, screens: module.screens.filter((screen) => offered(screen, can)) }))
        .filter((module) => module.screens.length > 0),
    [can],
  );
  const commands: Command[] = useMemo(() => paletteCommands(modules, can), [modules, can]);
  const current = modules.find((module) => location.pathname.startsWith(`/${module.key}/`));
  // The screen on show, whose help the top bar opens (its registry entry's, apps/app/registry.ts `help`).
  const screen = current ? screenAt(current, location.pathname) : undefined;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPalette((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => setMenu(false), [location.pathname]);
  // A phone draws a wide table one card a row, each cell under its column's name (lib/cellLabels.ts).
  useEffect(() => (pane.current ? keepCellsLabelled(pane.current) : undefined), []);
  // The plant's own name in the tab: it was the demo's, written into the page (seen on a first installation).
  useEffect(() => {
    document.title = me.company ? `${me.company} ERP` : "ERP";
  }, [me.company]);

  return (
    <div className="shell">
      <nav className="rail" aria-label={t("Modules")}>
        <NavLink to="/" end className="brand" aria-label={t("Home")}>
          <span>{initials(me.company ?? "")}</span>
        </NavLink>
        <NavLink to="/" end className="rail-item">
          <Icon name="home" />
          <span>{t("Home")}</span>
        </NavLink>
        {modules.map((module) => (
          <NavLink
            key={module.key}
            to={screenUrl(module, module.screens[0]!)}
            className={() => (current?.key === module.key ? "rail-item active" : "rail-item")}
          >
            <Icon name={module.icon} />
            <span>{t(module.label)}</span>
          </NavLink>
        ))}
        <div className="rail-foot">
          <button type="button" className="avatar" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu((open) => !open)} title={me.name}>
            {initials(me.name)}
          </button>
          {menu && (
            <div className="user-menu" role="menu">
              <strong>{me.name}</strong>
              <small>{me.roles.join(", ") || (me.is_superuser ? t("Administrator") : t("No role yet"))}</small>
              {me.second_factor && !me.second_factor.enrolled && (
                // Optional for this login; once set up, every sign-in asks the code (L12).
                <a role="menuitem" href="/accounts/second-factor/?next=/app/">{t("Set up two-factor sign-in")}</a>
              )}
              <Link role="menuitem" to="/sign-ins">{t("My sign-ins")}</Link>
              <LanguageChoice />
              {/* Signing out leaves nothing typed in this browser for the next person (review F4). */}
              <form method="post" action="/accounts/logout/" onSubmit={() => forgetEveryKeptDraft()}>
                <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken()} />
                <input type="hidden" name="next" value="/accounts/login/?next=/app/" />
                <button type="submit" role="menuitem">{t("Sign out")}</button>
              </form>
            </div>
          )}
        </div>
      </nav>
      <div className="main">
        <header className="topbar">
          <div className="crumbs">
            <span className="company">{me.company}</span>
            {current && <span className="sep">/</span>}
            {current && <span>{t(current.label)}</span>}
          </div>
          {current && (
            <ModuleTabs module={current} />
          )}
          <button type="button" className="goto" onClick={() => setPalette(true)}>
            <span>{t("Go to…")}</span>
            <kbd>Ctrl K</kbd>
          </button>
          {current && screen && <HelpButton module={current} screen={screen} />}
          <Bell />
        </header>
        {!online && (
          <div className="offline" role="status">
            {t("No network. What is on screen may be out of date; nothing can be saved until it is back.")}
          </div>
        )}
        <main className="content" ref={pane}>
          <SessionClock times={me.session} />
          <DraftOffer login={me.id} />
          <Outlet />
        </main>
      </div>
      <CommandPalette commands={commands} open={palette} onClose={() => setPalette(false)} />
    </div>
  );
}
