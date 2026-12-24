import { describe, expect, it } from "vitest";

import { clock, daysSaid } from "./words";

// hr13 and hr14: badges read "1.00 Day(S)" and half punches "08:05:00".
describe("payroll words", () => {
  it("says days as a person writes them", () => {
    expect(daysSaid("1.00")).toBe("1 day");
    expect(daysSaid("1.50")).toBe("1.5 days");
    expect(daysSaid("2.00")).toBe("2 days");
    expect(daysSaid("0.50")).toBe("0.5 days");
  });

  it("writes a punch to the minute", () => {
    expect(clock("08:05:00")).toBe("08:05");
    expect(clock(null)).toBe("");
  });
});
