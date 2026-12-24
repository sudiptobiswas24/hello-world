import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

// The 24 December drive (inv15): a return to stores led back to "Store issues", and a deleted return landed there.
vi.mock("../../auth/me", () => ({ useAccess: () => ({ can: () => true }) }));
vi.mock("../../api/hooks", () => ({
  useRecord: () => ({ data: { id: 7, number: "SRN-2026-00007", posted: false, issue_number: "SIS-2026-00002", lines: [] },
    isError: false, refetch: () => undefined }),
  useRows: () => ({ data: [], isPending: false, isError: false }),
  useGet: () => ({ data: undefined, isPending: true, isError: false }),
  useAct: () => ({ pending: false, run: () => Promise.resolve({ ok: true, data: {} }) }),
}));
vi.mock("../../api/client", async (original) => ({
  ...(await original<typeof import("../../api/client")>()),
  get: () => new Promise(() => undefined),
  list: () => new Promise(() => undefined),
}));

import StoreReturnForm from "./StoreReturnForm";

afterEach(() => { cleanup(); });

describe("A return to stores", () => {
  it("leads back to the returns, not to the issues", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const page = render(
      <QueryClientProvider client={client}>
        <RouterProvider router={createMemoryRouter([{ path: "/stores/issue-returns/:id", element: <StoreReturnForm /> }],
          { initialEntries: ["/stores/issue-returns/7"] })} />
      </QueryClientProvider>,
    );
    const back = await page.findByRole("link", { name: /Returns to stores/ });
    expect(back.getAttribute("href")).toBe("/stores/issue-returns");
    expect(page.queryByRole("link", { name: /Store issues/ })).toBeNull();
  });
});
