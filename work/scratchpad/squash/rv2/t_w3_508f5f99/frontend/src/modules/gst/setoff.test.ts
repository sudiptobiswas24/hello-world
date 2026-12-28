import { describe, expect, it } from "vitest";

import { HEAD_COLUMNS, headRows, type Working } from "./setoff";

const heads = (igst: string, cgst: string, sgst: string) => ({ igst, cgst, sgst, cess: "0.00" });
const nil = heads("0.00", "0.00", "0.00");

const november: Working = {
  period: "2026-11", date: "2026-12-20", due_date: "2026-12-20", days_late: 0, filed: false,
  opening: nil, added: nil, liability: heads("3600.00", "-9000.00", "-9000.00"), credit: nil,
  used: { igst: nil, cgst: nil, sgst: nil, cess: nil }, cash: heads("3600.00", "0.00", "0.00"), closing: nil,
  interest: nil, late_fee: {}, brought: nil, carried: heads("0.00", "-9000.00", "-9000.00"),
};

describe("a month whose output tax is below nil under a head", () => {
  it("shows what it brought and what it carries, by head", () => {
    const cgst = headRows(november).find((row) => row.id === "cgst")!;
    expect([cgst.liability, cgst.brought, cgst.cash, cgst.carried]).toEqual(["-9000.00", "0.00", "0.00", "-9000.00"]);
    expect(HEAD_COLUMNS.map((column) => column.label)).toContain("Output below nil, carried");
  });

  it("reads nil from a set-off made before the carry was kept", () => {
    const { brought: _brought, carried: _carried, ...older } = november;
    const igst = headRows(older).find((row) => row.id === "igst")!;
    expect([igst.brought, igst.carried]).toEqual(["0", "0"]);
  });
});
