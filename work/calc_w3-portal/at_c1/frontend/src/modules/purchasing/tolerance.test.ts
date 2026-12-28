import { describe, expect, it } from "vitest";

import { againstTheInvoice } from "./tolerance";

// Figures from the calc folder's scenarios.py (W9): a challan of 6,000 kg allows 30 kg short at the item's 0.5%.
describe("the weighbridge against the invoice", () => {
  it("is short of a lighter truck's invoice, within the tolerance or beyond it", () => {
    expect(againstTheInvoice("20.000", false)).toBe("short 20, within the tolerance");
    expect(againstTheInvoice("36.000", true)).toBe("short 36, beyond the tolerance: a claim");
  });

  it("is over a heavier truck's invoice, never short of it by a negative", () => {
    // The demo's lorry: 10,030 kg net for 10,000 invoiced, 6,018 kg of it against 6,000.
    expect(againstTheInvoice("-18.000", false)).toBe("over the invoice by 18");
    expect(againstTheInvoice("-30.000", false)).toBe("over the invoice by 30");
  });

  it("is as invoiced when the two agree", () => {
    expect(againstTheInvoice("0.000", false)).toBe("as invoiced");
    expect(againstTheInvoice("-0.000", false)).toBe("as invoiced");
  });
});
