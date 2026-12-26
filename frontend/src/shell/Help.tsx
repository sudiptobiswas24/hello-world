import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router";

import type { Module, Screen, ScreenHelp } from "../app/registry";
import { useAccess } from "../auth/me";
import { t } from "../lib/i18n";

/** The screen of `module` at `pathname`: the longest path that leads it, so "orders/5" is the orders screen. */
export function screenAt(module: Module, pathname: string): Screen | undefined {
  const rest = pathname.slice(module.key.length + 2);
  return module.screens
    .filter((screen) => rest === screen.path || rest.startsWith(`${screen.path}/`))
    .sort((a, b) => b.path.length - a.path.length)[0];
}

/**
 * What the help says for `screen`: its own, kept with its registry entry, or, where none is written yet, what any
 * screen of its shape does (a list searched, narrowed, opened and downloaded; New where the person may make one).
 */
export function helpFor(screen: Screen, can: (permission: string) => boolean): ScreenHelp & { written: boolean } {
  if (screen.help) return { ...screen.help, written: true };
  const steps = [
    t("Search with the box at the top of the list, or press / to go to it."),
    t("Narrow the list with the buttons under its title; Keep this view keeps the narrowing to open again."),
  ];
  if (screen.detail) steps.push(t("Open a row to see the record, its history and what can be done with it."));
  if (screen.create && can(screen.create)) steps.push(t("New makes one."));
  steps.push(t("CSV and Excel download every row the list shows; Group totals and charts them."));
  return { what: t("No help has been written for this screen yet; this is what every list does."), steps, written: false };
}

/** Help for the screen on show: a button in the top bar and the panel it opens, closed with Esc or Close. */
export function HelpButton({ module, screen }: { module: Module; screen: Screen }) {
  const { can } = useAccess();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const closer = useRef<HTMLButtonElement>(null);
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return undefined;
    closer.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  const help = helpFor(screen, can);
  return (
    <div className="help">
      <button type="button" className="help-button" aria-haspopup="dialog" aria-expanded={open}
        aria-label={t("Help for this screen")} title={t("Help for this screen")} onClick={() => setOpen((was) => !was)}>
        ?
      </button>
      {open && (
        <div className="help-panel" role="dialog" aria-label={t("Help: {screen}", { screen: screen.label })}>
          <header>
            <small>{t(module.label)}</small>
            <strong>{screen.label}</strong>
          </header>
          <p className={help.written ? undefined : "muted"}>{help.what}</p>
          <h3>{t("Steps")}</h3>
          <ol>
            {help.steps.map((step) => <li key={step}>{step}</li>)}
          </ol>
          <footer>
            <button ref={closer} type="button" className="btn" onClick={() => setOpen(false)}>{t("Close")}</button>
          </footer>
        </div>
      )}
    </div>
  );
}
