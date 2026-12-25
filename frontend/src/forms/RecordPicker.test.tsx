import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RecordPicker } from "./RecordPicker";

/**
 * While the next search is asked, the rows the last one found stay on the list. The list used to empty to
 * "Searching…" between the two, so a row being clicked went from under the pointer and the click chose nothing: the
 * add row's charge test (O495) failed whenever the list's first answer came just after the search changed.
 */

interface Row { id: number; code: string; name: string }
const FREIGHT: Row = { id: 7, code: "FRT", name: "Freight" };
const PACKING: Row = { id: 8, code: "PKG", name: "Packing" };

/** Answers the first search at once; holds every later one until `release` is called. */
function serve(rows: (url: string) => Row[]) {
  const asked: string[] = [];
  const held: (() => void)[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    asked.push(input);
    if (asked.length > 1) await new Promise<void>((done) => held.push(done));
    return new Response(JSON.stringify(rows(input)), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return { asked, release: () => held.splice(0).forEach((done) => done()) };
}

function Shown({ fixed }: { fixed?: Record<string, string> }) {
  const [chosen, setChosen] = useState<Row | null>(null);
  return (
    <>
      <RecordPicker<Row> endpoint="/api/accounting/charge-types/" value={chosen?.id ?? null}
        onChange={(_, row) => setChosen(row)} label={(row) => `${row.code} · ${row.name}`} fixed={fixed}
        ariaLabel="Charge" />
      <output aria-label="Chosen">{chosen?.name ?? ""}</output>
    </>
  );
}

function show(fixed?: Record<string, string>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const drawn = render(<QueryClientProvider client={client}><Shown fixed={fixed} /></QueryClientProvider>);
  return (next: Record<string, string>) =>
    drawn.rerender(<QueryClientProvider client={client}><Shown fixed={next} /></QueryClientProvider>);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// What each test waits for is held until it is let go, so no answer can come early or late: the time allowed is
// only for a machine slowed by other work (a full suite beside it ran these past vitest's 5 seconds).
const WAIT = { timeout: 15_000 };
const SLOW = 30_000;

describe("the record picker while the next search is asked", () => {
  it("keeps the rows found so far, and a click on one chooses it", async () => {
    const server = serve(() => [FREIGHT]);
    show();
    const box = screen.getByRole("combobox", { name: "Charge" });
    fireEvent.focus(box);
    const row = await screen.findByRole("option", { name: /FRT · Freight/ }, WAIT);
    fireEvent.change(box, { target: { value: "Fre" } });
    // The search goes out as typing pauses; its answer is held, so this is the moment between the two.
    await waitFor(() => expect(server.asked.some((url) => url.includes("search=Fre"))).toBe(true), WAIT);
    expect(screen.queryByText("Searching…")).toBeNull();
    expect(row.isConnected).toBe(true);
    fireEvent.mouseDown(screen.getByRole("option", { name: /FRT · Freight/ }));
    expect(screen.getByLabelText("Chosen").textContent).toBe("Freight");
    server.release();
  }, SLOW);

  it("does not keep another narrowing's rows while its own are asked", async () => {
    const server = serve((url) => (url.includes("expense_account__isnull=false") ? [PACKING] : [FREIGHT]));
    const narrow = show({ revenue_account__isnull: "false" });
    const box = screen.getByRole("combobox", { name: "Charge" });
    fireEvent.focus(box);
    expect(await screen.findByRole("option", { name: /FRT · Freight/ }, WAIT)).toBeTruthy();
    narrow({ expense_account__isnull: "false" });
    await waitFor(() => expect(server.asked.some((url) => url.includes("expense_account__isnull=false"))).toBe(true), WAIT);
    expect(screen.queryByRole("option", { name: /FRT · Freight/ })).toBeNull();
    expect(screen.getByText("Searching…")).toBeTruthy();
    server.release();
    expect(await screen.findByRole("option", { name: /PKG · Packing/ }, WAIT)).toBeTruthy();
  }, SLOW);
});
