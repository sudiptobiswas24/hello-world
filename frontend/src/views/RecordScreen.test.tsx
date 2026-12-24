import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AccessProvider } from "../auth/me";
import { DataTable } from "./DataTable";
import { shown, type FieldDef } from "./RecordScreen";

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
