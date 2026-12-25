import { describe, expect, it } from "vitest";

import { MODULES } from "../app/registry";
import { oneOf, singular, singularWord } from "./words";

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
  });

  it("leaves a word that only ends in s as it is", () => {
    expect(singularWord("process")).toBe("process");
    expect(singularWord("status")).toBe("status");
  });
});

/**
 * The palette's "New ..." for every screen a record can be made on. A label that is not a plural of one row read
 * oddly made singular: "New call and visit", "New login and role", "New TDS by customers", "New owed back by former
 * employees", "New gate register". Those screens say what one of theirs is (registry.ts `singular`).
 */
describe("the palette's New entry for every screen a record is made on", () => {
  const made = MODULES.flatMap((module) => module.screens.filter((screen) => screen.detail && screen.create)
    .map((screen) => ({ key: `${module.key}/${screen.path}`, said: `New ${oneOf(screen)}` })));
  const said = Object.fromEntries(made.map(({ key, said: words }) => [key, words]));

  it("names one record, as its form does, where the list's label does not", () => {
    expect(said["sales/activities"]).toBe("New call or visit");
    expect(said["sales/receipts"]).toBe("New receipt");
    expect(said["purchasing/payments"]).toBe("New payment");
    expect(said["accounts/chart"]).toBe("New account");
    expect(said["accounts/customer-tds"]).toBe("New TDS a customer deducted");
    expect(said["accounts/ports"]).toBe("New port or depot");
    expect(said["accounts/prepaids"]).toBe("New prepaid or deferred schedule");
    expect(said["payroll/advances"]).toBe("New advance or loan");
    expect(said["payroll/owed-back"]).toBe("New repayment or write-off");
    expect(said["payroll/attendance"]).toBe("New day's attendance");
    expect(said["stores/gate"]).toBe("New vehicle visit");
    expect(said["settings/logins"]).toBe("New login");
    expect(said["settings/gst-returns-filed"]).toBe("New GST return filed");
  });

  it("joins no two things with 'and' and ends in no plural, but where one record is named so", () => {
    const joined = new Set(["New full and final settlement", "New bank and PAN details"]);
    const plural = new Set(["New bill of materials", "New full and final settlement", "New bank and PAN details",
      "New material the customer sends", "New opening of the books"]);
    for (const { key, said: words } of made) {
      if (!joined.has(words)) expect(words, key).not.toMatch(/ and /);
      const last = words.split(" ").at(-1)!;
      if (!plural.has(words) && !/^[A-Z]{2,}/.test(last)) expect(singularWord(last), `${key}: ${words}`).toBe(last.toLowerCase());
    }
  });
});
