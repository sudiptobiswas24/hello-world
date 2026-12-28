import { act, render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it } from "vitest";

import { usePeriod, withChanges } from "./Statement";

let seen = "";
let period: ReturnType<typeof usePeriod> | null = null;

function Probe() {
  period = usePeriod(["from", "to", "page"], { from: "2026-12-24", to: "2026-12-24" });
  seen = useLocation().search;
  return null;
}

function open(search: string) {
  render(<MemoryRouter initialEntries={[`/accounts/day-book${search}`]}><Probe /></MemoryRouter>);
}

describe("a period kept in the address", () => {
  it("keeps both of two writes made in one tick (the day book's dates snapped back)", () => {
    open("?from=2026-04-01&to=2026-12-24&page=2");
    act(() => {
      period!.set("to", "2026-11-30");
      period!.set("page", "");
    });
    expect(new URLSearchParams(seen).get("to")).toBe("2026-11-30");
    expect(new URLSearchParams(seen).get("page")).toBeNull();
    expect(period!.values.to).toBe("2026-11-30");
  });

  it("writes several keys at once, an empty one taken off", () => {
    open("?page=3");
    act(() => period!.set({ from: "2026-04-01", page: "" }));
    expect(seen).toBe("?from=2026-04-01");
    act(() => period!.set("to", "2026-04-30"));
    expect(seen).toBe("?from=2026-04-01&to=2026-04-30");
  });

  it("changes only the keys it is given", () => {
    const next = withChanges(new URLSearchParams("a=1&b=2"), { b: "", c: "3" });
    expect(next.toString()).toBe("a=1&c=3");
  });
});
