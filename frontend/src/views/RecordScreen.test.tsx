import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AccessProvider } from "../auth/me";
import { DataTable } from "./DataTable";
import { today } from "../forms/fields";
import { blank, bodyFor, shown, type FieldDef } from "./RecordScreen";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ME = {
  id: 1, username: "suresh", name: "Suresh", is_superuser: false, roles: ["Store Keeper"], company: "Plant",
  time_zone: "Asia/Kolkata", permissions: ["accounting.view_account"],
};

/** A server that answers what it is given and 404 to anything else, and says what it was asked. */
function serve(routes: Record<string, unknown>): string[] {
  const asked: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    asked.push(url);
    const body = url === "/api/core/me/" ? ME : routes[url];
    return new Response(JSON.stringify(body ?? { detail: "Not found." }), {
      status: body === undefined ? 404 : 200, headers: { "Content-Type": "application/json" },
    });
  }));
  return asked;
}

function read(field: FieldDef, record: Record<string, unknown> & { id: number }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AccessProvider fallback={<p>Opening…</p>}>
        <output aria-label={field.label}>{shown(field, record, undefined)}</output>
      </AccessProvider>
    </QueryClientProvider>,
  );
  return screen.findByRole("status", { name: field.label });
}

const account = (permission?: string): FieldDef => ({
  key: "charged_to", label: "Charged to", kind: "pick",
  pick: { endpoint: "/api/accounting/accounts/", label: (row) => `${String(row.code)} · ${String(row.name)}`, permission },
});

describe("a chosen record that cannot be changed (inv5, gst7, acct3, hr5)", () => {
  it("is named as its picker names it, read once, not shown as its id", async () => {
    const asked = serve({ "/api/accounting/accounts/32/": { id: 32, code: "5400", name: "Repairs and maintenance" } });
    const box = await read(account("accounting.view_account"), { id: 1, charged_to: 32 });
    await vi.waitFor(() => expect(box.textContent).toBe("5400 · Repairs and maintenance"));
    expect(asked).toContain("/api/accounting/accounts/32/");
  });

  it("takes the name the server sends beside the id, and reads nothing for it", async () => {
    const asked = serve({});
    const field: FieldDef = { ...account(), key: "held_in", label: "Waits in" };
    const box = await read(field, { id: 1, held_in: 70, held_in_name: "1295 - Prepaid insurance" });
    expect(box.textContent).toBe("1295 - Prepaid insurance");
    expect(asked).toEqual(["/api/core/me/"]);
  });

  it("reads as its picker did once it cannot be changed, code and all, not by the name sent beside it", async () => {
    // An approved indent's 'Charged to' read 'Repairs and maintenance' where its draft's picker said
    // '5400 · Repairs and maintenance': the name the server sends stood in for the picker's label and lost the code.
    const asked = serve({ "/api/accounting/accounts/32/": { id: 32, code: "5400", name: "Repairs and maintenance" } });
    const box = await read(account("accounting.view_account"),
      { id: 1, charged_to: 32, charged_to_name: "Repairs and maintenance" });
    await vi.waitFor(() => expect(box.textContent).toBe("5400 · Repairs and maintenance"));
    expect(asked).toContain("/api/accounting/accounts/32/");
  });

  it("is named by the name sent beside it to whoever may not read the list, and nothing is read", async () => {
    const asked = serve({});
    const box = await read(account("hr.view_employee"), { id: 1, charged_to: 32, charged_to_name: "Repairs and maintenance" });
    expect(box.textContent).toBe("Repairs and maintenance");
    expect(asked).toEqual(["/api/core/me/"]);
  });

  it("is not read by whoever may not read the list, who is shown its number", async () => {
    const asked = serve({});
    const box = await read(account("hr.view_employee"), { id: 1, charged_to: 9 });
    expect(box.textContent).toBe("#9");
    expect(asked).toEqual(["/api/core/me/"]);
  });

  it("writes a saved time to the minute", async () => {
    serve({});
    const box = await read({ key: "time_in", label: "In", kind: "time" }, { id: 1, time_in: "10:30:00" });
    expect(box.textContent).toBe("10:30");
  });
});

describe("a row with nowhere to go (acct3)", () => {
  it("is not drawn as a link back to the page it is on", () => {
    const rows = [{ id: 1, month: "Dec 2026", entry: 7 }, { id: 2, month: "Jan 2027", entry: null }];
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <DataTable rows={rows} columns={[{ key: "month", label: "Month" }]}
            href={(row) => (row.entry ? `/app/accounts/journal/${String(row.entry)}` : "")} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const links = [...container.querySelectorAll("a")].map((link) => link.textContent);
    expect(links).toEqual(["Dec 2026"]);
  });
});

describe("what a new record starts as and sends (inv6, hr1, gst6)", () => {
  const indent: FieldDef[] = [
    { key: "indent_date", label: "Date", kind: "date" },
    { key: "needed_by", label: "Needed by", kind: "date" },
  ];
  const attendance: FieldDef[] = [
    { key: "on", label: "Day", kind: "date" },
    { key: "time_in", label: "In", kind: "time" },
    { key: "time_out", label: "Out", kind: "time" },
    { key: "note", label: "Note" },
  ];

  it("starts an indent's and a packaging movement's own day at today, and a day still to come empty", () => {
    expect(blank(indent)).toEqual({ id: 0, indent_date: today(), needed_by: null });
    expect(blank([{ key: "moved_on", label: "On", kind: "date" }]).moved_on).toBe(today());
  });

  it("starts a time as no time, so one left alone is not sent as text", () => {
    const fresh = blank(attendance);
    expect([fresh.time_in, fresh.time_out]).toEqual([null, null]);
    expect(bodyFor(attendance, { ...fresh, on: "2026-12-21", note: "Out at a customer all day" }, true))
      .toEqual({ note: "Out at a customer all day", on: "2026-12-21" });
  });

  it("leaves out of a new record what was left empty, so the server's own start applies", () => {
    const ledgers: FieldDef[] = [
      { key: "opening_igst", label: "Opening IGST credit", kind: "money" },
      { key: "opening_cess", label: "Opening cess credit", kind: "money" },
    ];
    expect(bodyFor(ledgers, { ...blank(ledgers), opening_igst: "1200.00" }, true)).toEqual({ opening_igst: "1200.00" });
  });

  it("sends a box that started with a figure and was cleared, so the server refuses it, not fills its default", () => {
    const entry: FieldDef[] = [
      { key: "bcd_rate", label: "Basic customs duty %", kind: "decimal", initial: "7.5" },
      { key: "sws_rate", label: "Social welfare surcharge % of duty", kind: "decimal", initial: "10" },
      { key: "cha_charges", label: "Clearing agent's charges", kind: "money" },
    ];
    expect(bodyFor(entry, { ...blank(entry), sws_rate: null }, true)).toEqual({ bcd_rate: "7.5", sws_rate: null });
    expect(bodyFor(indent, { ...blank(indent), indent_date: null }, true)).toEqual({ indent_date: null });
  });

  it("sends a box that started empty and was typed in and cleared, and leaves out one left alone", () => {
    const entry: FieldDef[] = [
      { key: "cha_charges", label: "Clearing agent's charges", kind: "money" },
      { key: "sws_rate", label: "Social welfare surcharge %", kind: "decimal" },
    ];
    expect(bodyFor(entry, blank(entry), true, new Set(["cha_charges"]))).toEqual({ cha_charges: null });
    expect(bodyFor(entry, blank(entry), true)).toEqual({});
  });

  it("still sends an emptied box on a saved record, where empty is the change", () => {
    expect(bodyFor(attendance, { time_in: null }, false)).toEqual({ time_in: null });
  });
});
