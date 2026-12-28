import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { createBrowserRouter, NavLink, Outlet, RouterProvider, type RouteObject } from "react-router";

import { ApiError, csrfToken, get } from "../api/client";
import { setPlantTimeZone } from "../lib/format";
import { ErrorPanel } from "../shell/ErrorPanel";
import { ToastProvider } from "../shell/Toasts";
import {
  Artwork, Complaints, Deliveries, DeliveryPage, Invoices, OrderPage, Orders, RaiseComplaint, Samples, Statement,
  SUMMARY, Summary, Tenders,
} from "./pages";
import type { SummaryData } from "./types";

/**
 * The customer portal (apps/portal): a customer's person reads their own orders, deliveries, invoices and
 * statement, raises a complaint and answers the artwork sent to them. Every address it asks is under
 * /api/portal/, which answers only their own party's records; the office's API refuses their login everywhere.
 */
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (failures, error) =>
        failures < 2 && !(error instanceof ApiError && ["forbidden", "not-found", "invalid", "signed-out"].includes(error.kind)),
      refetchOnWindowFocus: false,
    },
  },
});

const PAGES: [string, string][] = [
  ["/", "Your account"],
  ["/orders", "Orders"],
  ["/deliveries", "Deliveries"],
  ["/invoices", "Invoices"],
  ["/statement", "Statement"],
  ["/complaints", "Complaints"],
  ["/artwork", "Artwork"],
  ["/tenders", "Tenders"],
  ["/samples", "Samples"],
];

function Frame() {
  // The same key as the pages' own read of it (pages.tsx useRead), so it is asked once.
  const summary = useQuery({ queryKey: [SUMMARY, {}], queryFn: ({ signal }) => get<SummaryData>(SUMMARY, undefined, signal) });
  if (summary.data) setPlantTimeZone(summary.data.time_zone);
  return (
    <div className="portal">
      <header className="portal-head">
        <h1>
          {summary.data ? summary.data.party : "Customer portal"}
          <small>{summary.data ? `Customer portal of ${summary.data.company}` : "Opening..."}</small>
        </h1>
        <div className="who">
          {summary.data && <span>{summary.data.name}</span>}
          {/* Django's own page, which a portal login reaches (apps/core/outside.py SIGN_IN_PAGES). */}
          <a className="btn small ghost" href="/accounts/password_change/">Change password</a>
          <form method="post" action="/accounts/logout/">
            <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken()} />
            <input type="hidden" name="next" value="/accounts/login/?next=/portal/" />
            <button type="submit" className="btn small">Sign out</button>
          </form>
        </div>
      </header>
      {summary.data && (
        <nav className="portal-nav" aria-label="Portal">
          {PAGES.map(([path, label]) => (
            <NavLink key={path} to={path} end={path === "/"}>{label}</NavLink>
          ))}
        </nav>
      )}
      <main className="portal-main">
        {summary.error ? <ErrorPanel error={summary.error} retry={() => void summary.refetch()} /> : summary.data && <Outlet />}
      </main>
    </div>
  );
}

function NotHere() {
  return <ErrorPanel error={new ApiError(404, "not-found", ["There is no such page on the portal."])} />;
}

const routes: RouteObject[] = [
  {
    path: "/",
    element: <Frame />,
    children: [
      { index: true, element: <Summary /> },
      { path: "orders", element: <Orders /> },
      { path: "orders/:id", element: <OrderPage kind="orders" /> },
      { path: "samples", element: <Samples /> },
      { path: "samples/:id", element: <OrderPage kind="samples" /> },
      { path: "deliveries", element: <Deliveries /> },
      { path: "deliveries/:id", element: <DeliveryPage /> },
      { path: "invoices", element: <Invoices /> },
      { path: "statement", element: <Statement /> },
      { path: "complaints", element: <Complaints /> },
      { path: "complaints/raise", element: <RaiseComplaint /> },
      { path: "artwork", element: <Artwork /> },
      { path: "tenders", element: <Tenders /> },
      { path: "*", element: <NotHere /> },
    ],
  },
];

const router = createBrowserRouter(routes, { basename: "/portal" });

export function Portal() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>
  );
}
