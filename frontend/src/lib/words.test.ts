import { describe, expect, it } from "vitest";

import { singular, singularWord } from "./words";

describe("one of a list, named from its label (hr9)", () => {
  it("makes the last word of the name singular, whatever its ending", () => {
    expect(singular("Leave policies")).toBe("leave policy");
    expect(singular("Opportunities")).toBe("opportunity");
    expect(singular("Gate passes")).toBe("gate pass");
    expect(singular("Taxes")).toBe("tax");
    expect(singular("Price indices")).toBe("price index");
    expect(singular("Journal entries")).toBe("journal entry");
    expect(singular("Deliveries")).toBe("delivery");
    expect(singular("Purchase orders")).toBe("purchase order");
    expect(singular("Sales reps")).toBe("sales rep");
  });

  it("makes each of two joined names singular, and none after a word that ends the name", () => {
    expect(singular("Logins and roles")).toBe("login and role");
    expect(singular("Full and final settlements")).toBe("full and final settlement");
    expect(singular("Units of measure")).toBe("unit of measure");
    expect(singular("Bills of materials")).toBe("bill of materials");
    expect(singular("Requests for quotation")).toBe("request for quotation");
    expect(singular("Material the customer sends")).toBe("material the customer sends");
  });

  it("keeps initials, and a label that is not a plural, as they are", () => {
    expect(singular("GST cash challans")).toBe("GST cash challan");
    expect(singular("Bank and PAN")).toBe("bank and PAN");
    expect(singular("Attendance")).toBe("attendance");
    expect(singular("Prepaid and deferred")).toBe("prepaid and deferred");
    expect(singular("Money received")).toBe("receipt");
  });

  it("leaves a word that only ends in s as it is", () => {
    expect(singularWord("process")).toBe("process");
    expect(singularWord("status")).toBe("status");
  });
});
