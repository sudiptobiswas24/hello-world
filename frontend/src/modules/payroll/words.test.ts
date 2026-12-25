import { describe, expect, it } from "vitest";

import { advanceSaid, clock, counted, daysSaid } from "./words";

// hr13 and hr14: badges read "1.00 Day(S)" and half punches "08:05:00".
describe("payroll words", () => {
  it("says days as a person writes them", () => {
    expect(daysSaid("1.00")).toBe("1 day");
    expect(daysSaid("1.50")).toBe("1.5 days");
    expect(daysSaid("2.00")).toBe("2 days");
    expect(daysSaid("0.50")).toBe("0.5 days");
  });

  it("counts rows and days in words, not row(s)", () => {
    expect(counted(1, "row")).toBe("1 row");
    expect(counted(2, "row")).toBe("2 rows");
    expect(counted(0, "day")).toBe("0 days");
  });

  it("says an advance in the app's own forms", () => {
    expect(advanceSaid({ kind: "Salary advance", given: "5000.00", recover_from: "2026-12-01" }))
      .toBe("Salary advance of 5,000.00 from 01 Dec 2026");
  });

  it("writes a punch to the minute", () => {
    expect(clock("08:05:00")).toBe("08:05");
    expect(clock(null)).toBe("");
  });
});
