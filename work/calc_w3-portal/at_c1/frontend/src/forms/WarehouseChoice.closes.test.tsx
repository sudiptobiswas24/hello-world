import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WarehouseChoice } from "./WarehouseChoice";

/**
 * O872: after Confirm called go(chosen), the choice stayed open on a screen that stays put (the purchasing order's
 * "Send components" hid it by remounting with a key). It closes now, and the button is offered again.
 */

const STORES = [
  { id: 1, code: "MAIN", name: "Main store", is_active: true, is_quarantine: false, is_transit: false, consignment_vendor: null, held_for: null },
  { id: 2, code: "YARD", name: "Yard", is_active: true, is_quarantine: false, is_transit: false, consignment_vendor: null, held_for: null },
];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("WarehouseChoice", () => {
  it("closes once Confirm has gone, and offers its button again", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(STORES), {
      status: 200, headers: { "Content-Type": "application/json" } })));
    const go = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <WarehouseChoice label="Send components" prompt="Send from" confirm="Send" needsOne pending={false} go={go} />
      </QueryClientProvider>,
    );
    const open = await screen.findByRole("button", { name: "Send components" });
    await waitFor(() => expect((open as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(open);
    fireEvent.change(await screen.findByRole("combobox"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(go).toHaveBeenCalledWith(2);
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.getByRole("button", { name: "Send components" })).toBeTruthy();
  });
});
