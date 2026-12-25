import { screenUrl, type Module } from "../app/registry";
import { oneOf } from "../lib/words";
import type { Command } from "./CommandPalette";

/**
 * What Ctrl+K offers: every screen given (already narrowed to what the person may read), and a New entry beside each
 * list a record is made on that they may make. A New entry is found by the list's own name too, as the navigation
 * reads it: its label says one record ("New production entry"), and "new output" found nothing once it stopped being
 * made from the list's name (review of the palette's one-record names).
 */
export function paletteCommands(modules: Module[], can: (permission: string) => boolean): Command[] {
  return [
    { label: "Home", hint: "Start", href: "/" },
    ...modules.flatMap((module) =>
      module.screens.flatMap((screen) => [
        { label: screen.label, hint: module.label, href: screenUrl(module, screen), keywords: screen.keywords },
        ...(screen.detail && screen.create && can(screen.create)
          ? [{
            label: `New ${oneOf(screen)}`, hint: module.label, href: `${screenUrl(module, screen)}/new`,
            keywords: `create add ${screen.keywords ?? ""}`, list: screen.label,
          }]
          : []),
      ]),
    ),
  ];
}
