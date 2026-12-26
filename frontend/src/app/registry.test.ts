import { describe, expect, it } from "vitest";

import { recordUrl } from "./registry";

describe("where a record the server names opens", () => {
  it("is the page of the screen that reads its kind, not the API's path (review F5)", () => {
    expect(recordUrl("sales.salesorder", "1")).toBe("/sales/orders/1");
    expect(recordUrl("purchasing.purchaseorder", "7")).toBe("/purchasing/orders/7");
    expect(recordUrl("inventory.stockadjustment", "3")).toBe("/stores/adjustments/3");
    expect(recordUrl("sales.invoice", "12")).toBe("/sales/invoices/12");
    expect(recordUrl("sales.lead", "4")).toBe("/sales/leads/4");
  });

  it("is nowhere for a kind no screen has a page for, or an id that is not a number", () => {
    expect(recordUrl("core.notification", "1")).toBeNull();
    expect(recordUrl("sales.salesorder", "new")).toBeNull();
    expect(recordUrl("nonsense", "1")).toBeNull();
  });
});
