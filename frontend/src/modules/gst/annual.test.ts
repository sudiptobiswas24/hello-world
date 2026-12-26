import { describe, expect, it } from "vitest";
import { endedYears } from "./annual";

describe("endedYears", () => {
  it("is the years ended by the day, newest first", () => {
    expect(endedYears("2026-12-26")[0]).toEqual(["2025-26", "2025-26"]);
    expect(endedYears("2026-04-01")[0]).toEqual(["2025-26", "2025-26"]);
    expect(endedYears("2026-03-31")[0]).toEqual(["2024-25", "2024-25"]);
    expect(endedYears("2026-12-26")).toHaveLength(6);
  });
});
