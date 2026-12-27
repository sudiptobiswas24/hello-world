import { describe, expect, it } from "vitest";

import { yearOf } from "./Form26as";

describe("yearOf", () => {
  it("names the financial year a day falls in, from 1 April", () => {
    expect(yearOf("2026-03-31")).toBe("2025-26");
    expect(yearOf("2026-04-01")).toBe("2026-27");
    expect(yearOf("2027-01-15")).toBe("2026-27");
    expect(yearOf("2099-12-31")).toBe("2099-00");
  });
});
