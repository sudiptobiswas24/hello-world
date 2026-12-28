import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useAct } from "../api/hooks";
import { AccessProvider } from "../auth/me";
import { Field } from "../forms/fields";
import { useDraft } from "../forms/useDraft";
import { ToastProvider } from "../shell/Toasts";
import { RecordScreen, type FieldDef } from "./RecordScreen";

/**
 * A record screen and a hand-built document form as a person uses them: what Create sends, the refusal beside each
 * box, read with the box (aria-describedby), and the toast naming each box as the form does (acct4, inv6).
 */

const ME = {
  id: 1, username: "meena", name: "Meena", is_superuser: false, roles: ["Purchase Officer"], company: "Plant",
  time_zone: "Asia/Kolkata",
  permissions: ["purchasing.add_billofentry", "purchasing.view_billofentry", "inventory.change_gatepass"],
};
const EMPTY = "This cannot be left empty.";

/** Answers the sign-in and the records given, refuses every POST with `refusal`, and keeps what each POST sent. */
function serve(refusal: Record<string, string[]>, records: Record<string, unknown> = {}) {
  const posted: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    if (url.startsWith("/api/core/me/")) return json(ME);
    if (records[url] !== undefined && init?.method !== "POST") return json(records[url]);
    if (init?.method === "POST") {
      posted.push(JSON.parse(String(init.body)) as Record<string, unknown>);
      return json(refusal, 400);
    }
    return json([]);
  }));
  return posted;
}

function show(path: string, element: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <AccessProvider fallback={<p>Opening…</p>}>
          <RouterProvider router={createMemoryRouter([{ path: "/:area/:list/:id", element }], { initialEntries: [path] })} />
        </AccessProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ENTRY: FieldDef[] = [
  { key: "entry_number", label: "Bill of entry number" },
  { key: "cha_charges", label: "Clearing agent's charges", kind: "money" },
  { key: "sws_rate", label: "Social welfare surcharge %", kind: "decimal" },
];

function Entry() {
  return (
    <RecordScreen endpoint="/api/purchasing/bills-of-entry/" back="/purchasing/bills-of-entry" backLabel="Bills of entry"
      newTitle="New bill of entry" heading={(row) => String(row.entry_number)} fields={ENTRY}
      permissions={{ add: "purchasing.add_billofentry", change: "purchasing.change_billofentry" }} />
  );
}

/** The sentences a box is described by, as a screen reader reads them after its name. */
const describing = (box: HTMLElement) =>
  (box.getAttribute("aria-describedby") ?? "").split(" ").filter(Boolean)
    .map((id) => document.getElementById(id)?.textContent ?? "").join(" ");

describe("a new record's box typed in and cleared (inv6)", () => {
  it("is sent empty, so the server refuses it, where a box left alone is not sent", async () => {
    const posted = serve({ cha_charges: [EMPTY] });
    show("/purchasing/bills-of-entry/new", <Entry />);
    fireEvent.change(await screen.findByLabelText("Bill of entry number"), { target: { value: "2045671" } });
    const charges = screen.getByLabelText("Clearing agent's charges");
    fireEvent.change(charges, { target: { value: "500" } });
    fireEvent.change(charges, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toEqual({ entry_number: "2045671", cha_charges: null });
  });
});

describe("a refusal beside its box", () => {
  it("is read with the box, and the toast names the box as the sheet does", async () => {
    serve({ cha_charges: [EMPTY] });
    show("/purchasing/bills-of-entry/new", <Entry />);
    fireEvent.click(await screen.findByRole("button", { name: "Create" }));
    const charges = screen.getByLabelText("Clearing agent's charges");
    await waitFor(() => expect(describing(charges)).toBe(EMPTY));
    expect(charges.getAttribute("aria-invalid")).toBe("true");
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain(`Clearing agent's charges: ${EMPTY}`));
  });
});

/** A document form built by hand, as the order, invoice and payment forms are: no labels handed to the action. */
function Indent() {
  const draft = useDraft<Record<string, unknown>>({ indent_date: null });
  const act = useAct();
  return (
    <form aria-label="Indent" onSubmit={(event) => {
      event.preventDefault();
      void act.run("POST", "/api/inventory/indents/", draft.value).then((outcome) => {
        if (!outcome.ok) draft.failed(outcome.error);
      });
    }}>
      <Field label="Date" errors={draft.errors.indent_date}>
        {(id) => <input id={id} type="date" onChange={(event) => draft.set("indent_date", event.target.value)} />}
      </Field>
      <button type="submit">Create</button>
    </form>
  );
}

describe("a refusal on a form built by hand (acct4, inv6)", () => {
  it("is toasted under the box's own name, not the server's key, and keeps it once the box is corrected", async () => {
    serve({ indent_date: [EMPTY] });
    show("/stores/indents/new", <Indent />);
    fireEvent.click(await screen.findByRole("button", { name: "Create" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain(`Date: ${EMPTY}`));
    expect(screen.getByRole("status").textContent).not.toContain("Indent date");
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-24" } });
    expect(screen.getByRole("status").textContent).toContain(`Date: ${EMPTY}`);
  });
});

describe("a refusal of one of a record screen's own actions", () => {
  it("names the record's box as the sheet does: 'Out for repair at', not 'Repair warehouse'", async () => {
    const said = "A returnable pass carrying stock is out at a repairer's warehouse.";
    serve({ repair_warehouse: [said] }, {
      "/api/inventory/gate-passes/5/": { id: 5, number: "GP-2026-00005", status: "approved", repair_warehouse: null },
    });
    show("/stores/gate-passes/5", (
      <RecordScreen endpoint="/api/inventory/gate-passes/" back="/stores/gate-passes" backLabel="Gate passes"
        newTitle="New gate pass" heading={(row) => String(row.number)}
        fields={[{ key: "repair_warehouse", label: "Out for repair at", kind: "text" }]}
        permissions={{ change: "inventory.change_gatepass" }}
        actions={[{ label: "Out on foot", path: "leave", permission: "inventory.change_gatepass", done: "Out" }]} />
    ));
    fireEvent.click(await screen.findByRole("button", { name: "Out on foot" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain(`Out for repair at: ${said}`));
  });
});
