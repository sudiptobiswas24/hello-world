import { describe, expect, it } from "vitest";

import { readFileSync } from "node:fs";

// Read as the file is written: vitest hands a stylesheet imported as text back empty.
const css = readFileSync(`${process.cwd()}/src/styles/app.css`, "utf8");

describe("a badge's words (hr13)", () => {
  it("capitalises the first letter only, not every word", () => {
    const pill = css.match(/^\.pill \{[^}]*\}/m)?.[0] ?? "";
    expect(pill).not.toBe("");
    expect(pill).not.toContain("capitalize");
    expect(css).toMatch(/^\.pill::first-letter \{ text-transform: uppercase; \}/m);
  });
});
