import { describe, expect, it } from "vitest";

import { MODULES, offered, screenUrl } from "../app/registry";
import { rank } from "./CommandPalette";
import { paletteCommands } from "./commands";

/**
 * A New entry says one record ("New production entry", "New login"), and is found by the list's name as the
 * navigation reads it too: with only the screen's keywords beside it, "new output", "new gate register" and
 * "new logins and roles" found nothing (review of the palette's one-record names).
 */
const everyone = () => true;
const modules = MODULES.map((module) => ({ ...module, screens: module.screens.filter((screen) => offered(screen, everyone)) }));
const commands = paletteCommands(modules, everyone);
const first = (typed: string) => rank(commands, typed)[0]?.href;

describe("the palette's New entry", () => {
  it("is found by 'new' and the list's name, where its label names one record otherwise", () => {
    expect(first("new output")).toBe("/production/output/new");
    expect(first("new gate register")).toBe("/stores/gate/new");
    expect(first("new logins and roles")).toBe("/settings/logins/new");
  });

  it("comes first for 'new' and the name of every list a record is made on", () => {
    const made = modules.flatMap((module) => module.screens
      .filter((screen) => screen.detail && screen.create)
      .map((screen) => ({ name: screen.label, typed: `new ${screen.label.toLowerCase()}`, href: `${screenUrl(module, screen)}/new` })));
    // Each list's "new <name>" ranked once, before anything is compared: asked inside the comparison, it was ranked
    // again for each list of the same name and once more for each one missed (O888).
    const ranked = new Map(made.map(({ typed }) => [typed, first(typed)]));
    // Two lists of one name (Budgets in Purchasing and in Accounts) are told apart by the module typed after it.
    const missed = made
      .filter(({ name, typed }) => !made.some((other) => other.name === name && other.href === ranked.get(typed)))
      .map(({ typed, href }) => `${typed} -> ${ranked.get(typed) ?? "nothing"} (not ${href})`);
    expect(missed).toEqual([]);
    expect(first("new budgets accounts")).toBe("/accounts/budgets/new");
    expect(first("new budgets purchasing")).toBe("/purchasing/budgets/new");
    // Every list a record is made on, each ranked once against every command: about 1 s alone, and past vitest's 5 s
    // default with the whole run beside it on a loaded machine (w3-portal: timed out twice there, passed alone; O888 in
    // three more areas). The machine's speed decided it; the work grows with each list and each command, so it has
    // the time it takes.
  }, 60_000);

  it("is a list's own before one whose name only shares a word of it", () => {
    expect(first("new bills")).toBe("/purchasing/bills/new");
    expect(first("new bills of entry")).toBe("/purchasing/bills-of-entry/new");
    expect(first("new employees")).toBe("/payroll/employees/new");
  });

  it("is offered only to whoever may make one", () => {
    const reads = (permission: string) => !permission.startsWith("manufacturing.add_");
    const hrefs = paletteCommands(modules, reads).map((command) => command.href);
    expect(hrefs).toContain("/production/output");
    expect(hrefs).not.toContain("/production/output/new");
  });
});
