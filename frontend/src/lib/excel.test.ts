import { createElement } from "react";
import { describe, expect, it } from "vitest";

import { excelCell, footCell, rawCell, sheetOf, textOf } from "./excel";
import { date, money } from "./format";

type Row = Record<string, unknown>;

describe("a screen's cells as a workbook's", () => {
  it("sends an amount as its exact text, never a float", () => {
    expect(excelCell({ key: "total", label: "Total", kind: "money" }, { total: "1000000.05" })).toEqual({ n: "1000000.05" });
    expect(excelCell({ key: "quantity", label: "Kg", kind: "quantity" }, { quantity: "12.345" })).toEqual({ n: "12.345" });
  });

  it("sends a day drawn by date() as the day, and words drawn instead as words", () => {
    const due = { key: "due_on", label: "Due", render: (row: Row) => date(row.due_on as string) || "Never calibrated" };
    expect(excelCell(due, { due_on: "2026-03-01" })).toEqual({ d: "2026-03-01" });
    expect(excelCell(due, { due_on: null })).toBe("Never calibrated");
    const number = { key: "number", label: "Number", render: (row: Row) => (row.number as string) || "Draft" };
    expect(excelCell(number, { number: "" })).toBe("Draft");
    expect(excelCell(number, { number: "0012" })).toBe("0012");
  });

  it("sends an amount drawn by money() as the amount, and a drawn blank as empty", () => {
    const value = { key: "total_value", label: "Value", render: (row: Row) => money(row.total_value as string) };
    expect(excelCell(value, { total_value: "1250.50" })).toEqual({ n: "1250.50" });
    const retired = { key: "is_active", label: "", render: (row: Row) => (row.is_active ? "" : "Retired") };
    expect(excelCell(retired, { is_active: true })).toBeNull();
    expect(excelCell(retired, { is_active: false })).toBe("Retired");
  });

  it("reads the words through the elements a cell is drawn with", () => {
    const pill = { key: "state", label: "State", render: (row: Row) => createElement("span", { className: "pill" }, `${String(row.state)} now`) };
    expect(excelCell(pill, { state: "open" })).toBe("open now");
    expect(textOf(createElement("a", null, "INV-", createElement("b", null, 7)))).toBe("INV-7");
  });

  it("keeps a code that looks like a number as text, and types what the server sent by its shape", () => {
    expect(rawCell("0012")).toBe("0012");
    expect(rawCell("24AAACB1234F1Z5")).toBe("24AAACB1234F1Z5");
    expect(rawCell("18.00")).toEqual({ n: "18.00" });
    expect(rawCell("2026-03-01T10:30:00+05:30")).toEqual({ t: "2026-03-01T10:30:00+05:30" });
    expect(rawCell(true)).toBe(true);
    expect(rawCell(["a", "b"])).toBe("a; b");
    expect(excelCell({ key: "status", label: "Status", kind: "status" }, { status: "part_paid" })).toBe("part paid");
  });

  it("reads a total under a column back to its figure", () => {
    expect(footCell("10,00,000.05")).toEqual({ n: "1000000.05" });
    expect(footCell("-1,525.50")).toEqual({ n: "-1525.50" });
    expect(footCell("Total")).toBe("Total");
    expect(footCell(null)).toBeNull();
  });

  it("names the currency where a row is in another, and leaves out the screen's own button columns", () => {
    const sheet = sheetOf<Row>([{ key: "number", label: "Number" }, { key: "total", label: "Total", kind: "money" },
      { key: "_go", label: "" }], [{ number: "A", total: "10.00" }, { number: "B", total: "5.00", foreign_currency: "USD" }]);
    expect(sheet.columns.map((column) => column.label)).toEqual(["Number", "Total", "Currency"]);
    // Each column names its field: the server compares each cell with that field of its row, not the whole row.
    expect(sheet.columns.map((column) => column.key)).toEqual(["number", "total", "foreign_currency"]);
    expect(sheet.rows).toEqual([["A", { n: "10.00" }, null], ["B", { n: "5.00" }, "USD"]]);
    expect(sheet.notes).toHaveLength(1);
  });
});
