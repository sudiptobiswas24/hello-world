import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import { mayTryAgain } from "../shell/ErrorPanel";
import { choiceOptions, startingAt } from "./ReportView";

describe("what a report's choice offers (hr12)", () => {
  it("offers All once, and not where a choice of its own already means it", () => {
    const by = { key: "by", label: "By", kind: "choice" as const,
      choices: [["", "No notice short"], ["employee", "The employee (resigned)"], ["employer", "The employer"]] as [string, string][] };
    expect(choiceOptions(by).map(([, label]) => label)).toEqual(["No notice short", "The employee (resigned)", "The employer"]);
    const days = { key: "notice", label: "Notice, days", kind: "choice" as const, choices: [["30", "30"]] as [string, string][] };
    expect(choiceOptions(days)).toEqual([["", "All"], ["30", "30"]]);
    expect(choiceOptions({ ...days, required: true })).toEqual([["30", "30"]]);
  });
});

describe("when asking again could help (hr12)", () => {
  it("offers it for the network and the server, not for a refusal", () => {
    expect(mayTryAgain(new ApiError(400, "invalid", ["The year 2026-27 is not open."]))).toBe(false);
    expect(mayTryAgain(new ApiError(403, "forbidden", ["No."]))).toBe(false);
    expect(mayTryAgain(new ApiError(0, "offline", ["Unreachable."]))).toBe(true);
    expect(mayTryAgain(new ApiError(500, "server", ["Fault."]))).toBe(true);
  });
});

describe("a report's year starts as it draws (O911)", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("moves to the new year on 1 April in the plant's day, with nothing loaded again", () => {
    vi.useFakeTimers();
    // 31 March 2027, 23:00 in Kolkata, is still the year that began on 1 April 2026.
    vi.setSystemTime(new Date("2027-03-31T17:30:00Z"));
    expect(startingAt("year-start")).toBe("2026-04-01");
    // Half an hour later it is 1 April there (UTC still reads 31 March): the new year.
    vi.setSystemTime(new Date("2027-03-31T18:30:00Z"));
    expect(startingAt("year-start")).toBe("2027-04-01");
    vi.setSystemTime(new Date("2027-01-15T06:00:00Z"));
    expect(startingAt("year-start")).toBe("2026-04-01");
  });
});
