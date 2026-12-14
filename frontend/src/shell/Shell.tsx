import { useEffect, useMemo, useRef, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";

import { csrfToken } from "../api/client";
import { MODULES, offered, screenUrl } from "../app/registry";
import { useAccess } from "../auth/me";
import { CommandPalette, type Command } from "./CommandPalette";
import { Icon } from "./Icon";
import { ModuleTabs } from "./ModuleTabs";
import { forgetEveryKeptDraft } from "../forms/useDraft";
import { keepCellsLabelled } from "../lib/cellLabels";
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

function singular(label: string): string {
  const special: Record<string, string> = {
    "Money received": "receipt", "Money paid": "payment", Deliveries: "delivery", "Purchase orders": "purchase order", "Journal entries": "journal entry", "Pay runs": "pay run",
    "Chart of accounts": "account",
  };
  return special[label] ?? label.toLowerCase().replace(/s$/, "");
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
  const commands: Command[] = useMemo(
    () => [
      { label: "Home", hint: "Start", href: "/" },
      ...modules.flatMap((module) =>
        module.screens.flatMap((screen) => [
          { label: screen.label, hint: module.label, href: screenUrl(module, screen), keywords: screen.keywords },
          ...(screen.detail && screen.create && can(screen.create)
            ? [{ label: `New ${singular(screen.label)}`, hint: module.label, href: `${screenUrl(module, screen)}/new`, keywords: `create add ${screen.keywords ?? ""}` }]
            : []),
        ]),
      ),
    ],
    [modules, can],
  );
  const current = modules.find((module) => location.pathname.startsWith(`/${module.key}/`));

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
      <nav className="rail" aria-label="Modules">
        <NavLink to="/" end className="brand" aria-label="Home">
          <span>{initials(me.company ?? "")}</span>
        </NavLink>
        <NavLink to="/" end className="rail-item">
          <Icon name="home" />
          <span>Home</span>
        </NavLink>
        {modules.map((module) => (
          <NavLink
            key={module.key}
            to={screenUrl(module, module.screens[0]!)}
            className={() => (current?.key === module.key ? "rail-item active" : "rail-item")}
          >
            <Icon name={module.icon} />
            <span>{module.label}</span>
          </NavLink>
        ))}
        <div className="rail-foot">
          <button type="button" className="avatar" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu((open) => !open)} title={me.name}>
            {initials(me.name)}
          </button>
          {menu && (
            <div className="user-menu" role="menu">
              <strong>{me.name}</strong>
              <small>{me.roles.join(", ") || (me.is_superuser ? "Administrator" : "No role yet")}</small>
              {me.second_factor && !me.second_factor.enrolled && (
                // Optional for this login; once set up, every sign-in asks the code (L12).
                <a role="menuitem" href="/accounts/second-factor/?next=/app/">Set up two-factor sign-in</a>
              )}
              {/* Signing out leaves nothing typed in this browser for the next person (review F4). */}
              <form method="post" action="/accounts/logout/" onSubmit={() => forgetEveryKeptDraft()}>
                <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken()} />
                <input type="hidden" name="next" value="/accounts/login/?next=/app/" />
                <button type="submit" role="menuitem">Sign out</button>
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
            {current && <span>{current.label}</span>}
          </div>
          {current && (
            <ModuleTabs module={current} />
          )}
          <button type="button" className="goto" onClick={() => setPalette(true)}>
            <span>Go to…</span>
            <kbd>Ctrl K</kbd>
          </button>
        </header>
        {!online && (
          <div className="offline" role="status">
            No network. What is on screen may be out of date; nothing can be saved until it is back.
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
