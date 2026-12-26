import { describe, expect, it } from "vitest";

import { MODULES } from "../app/registry";
import { helpFor, screenAt } from "./Help";

const settings = MODULES.find((module) => module.key === "settings")!;

describe("help for a screen", () => {
  it("finds the screen on show by the longest path that leads it, a record's page included", () => {
    expect(screenAt(settings, "/settings/company")?.path).toBe("company");
    expect(screenAt(settings, "/settings/company/3")?.path).toBe("company");
    expect(screenAt(settings, "/settings/nothing-here")).toBeUndefined();
  });

  it("is written, kept with the registry entry, for every screen of Settings", () => {
    const unwritten = settings.screens.filter((screen) => !screen.help || !screen.help.what || screen.help.steps.length < 2);
    expect(unwritten.map((screen) => screen.path)).toEqual([]);
  });

  it("says what every list does where a screen has none yet, New only to whoever may make one", () => {
    const screen = { path: "x", label: "X", permission: "a.view_x", create: "a.add_x", load: async () => ({ default: () => null }),
      detail: async () => ({ default: () => null }) };
    const may = helpFor(screen, () => true);
    expect(may.written).toBe(false);
    expect(may.steps).toContain("New makes one.");
    expect(helpFor(screen, () => false).steps).not.toContain("New makes one.");
  });
});
