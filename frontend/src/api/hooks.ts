import { type Query as Query_, type QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useContext, useRef } from "react";

import { useToast } from "../shell/Toasts";
import { ApiError, get, list, send, toldAs, type Query } from "./client";
import { FormLabels, labelsShown } from "./labels";

/** One document, by id. */
export function useRecord<T>(endpoint: string, id: string | number | undefined) {
  return useQuery<T, ApiError>({
    queryKey: ["record", endpoint, String(id)],
    queryFn: ({ signal }) => get<T>(`${endpoint}${id}/`, undefined, signal),
    enabled: id !== undefined && id !== "new",
    staleTime: 5_000,
  });
}

/**
 * A short master list read whole and kept: taxes, warehouses, currencies,
 * payment terms. Not for anything that grows with the business.
 */
export function useReference<T>(endpoint: string, query?: Query, enabled = true) {
  return useQuery<T[], ApiError>({
    queryKey: ["reference", endpoint, query],
    queryFn: async ({ signal }) => (await list<T>(endpoint, { page_size: 500, ...query }, signal)).rows,
    staleTime: 10 * 60_000,
    // Asked only of someone who may read it: a 403 on every open is a fault.
    enabled,
  });
}

/**
 * One page of a list with how many there are in all, for a panel that
 * must say when it is showing only part: a pay run of 600 people, a
 * receipt applied to 250 invoices.
 */
export function usePage<T>(endpoint: string, query: Query, page: number, size: number, enabled = true) {
  return useQuery<{ rows: T[]; total: number }, ApiError>({
    queryKey: ["list", endpoint, query, page, size],
    queryFn: async ({ signal }) => {
      const result = await list<T>(endpoint, { ...query, page, page_size: size }, signal);
      return { rows: result.rows, total: result.total };
    },
    enabled,
    staleTime: 5_000,
    placeholderData: (previous) => previous,
  });
}

/** The rows of any list, for a panel on another document. */
export function useRows<T>(endpoint: string, query: Query, enabled = true) {
  return useQuery<T[], ApiError>({
    queryKey: ["list", endpoint, query],
    queryFn: async ({ signal }) => (await list<T>(endpoint, { page_size: 200, ...query }, signal)).rows,
    enabled,
    staleTime: 5_000,
  });
}

/**
 * Everything a write may have moved is read again. A first read still on
 * its way was asked before the write, and the query library would hand
 * its answer back as the new one (it joins a fetch in flight unless there
 * is data to keep): a 2B kept while the match was still loading showed
 * "Nothing matched yet." until the page was opened again. So such a read
 * is cancelled first, and asked again with the rest.
 */
export async function readAgainAfter(queryClient: QueryClient, path: string, leaving = false) {
  const moved = (query: Query_) => {
    const [kind, endpoint] = query.queryKey;
    // A short master (currencies, countries) is read once and kept for
    // the session; a write to it is the one time it changes.
    if (kind === "reference") return typeof endpoint === "string" && path.startsWith(endpoint);
    return kind !== "me";
  };
  await queryClient.cancelQueries({
    predicate: (query) => moved(query) && query.state.data === undefined && query.state.fetchStatus === "fetching",
  });
  // A page about to leave what it shows (a deleted record, going back to its list) marks every read to be asked
  // again where it is next shown, and asks none now: asked now, the deleted record and each of its panels came back
  // 404 on the way out of every delete (inv13, gst9).
  await queryClient.invalidateQueries({ predicate: moved, refetchType: leaving ? "none" : "active" });
}

export interface ActOptions<R> {
  /** What to tell the person when it worked. */
  done?: string | ((result: R) => string);
  onDone?: (result: R) => void;
  /**
   * The form's own names for its boxes, by the server's key: a refusal's toast says them (acct4). Seldom needed: the
   * toast also takes the names the screen gives (FormLabels) and those of the boxes showing the refusal (labels.ts).
   */
  labels?: Record<string, string>;
  /**
   * Where the page goes once it is done, when what it shows is gone (a delete goes back to the list). Nothing is
   * read again before it goes: each read is asked again where it is next shown (readAgainAfter).
   */
  away?: (result: R) => void;
}

/**
 * Something the person does to a document: confirm, post, credit. The
 * button is held while it runs (a second click does nothing), the
 * outcome is announced, and every list and document is read again,
 * because one action moves several (posting an invoice changes the
 * order's billed figures and the customer's balance).
 */
export function useAct<R = unknown>() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const screenLabels = useRef<Record<string, string>>({});
  screenLabels.current = useContext(FormLabels);
  const mutation = useMutation<R, ApiError, { method: "POST" | "PATCH" | "DELETE" | "PUT"; path: string; body?: unknown; options?: ActOptions<R> }>({
    mutationFn: ({ method, path, body }) => send<R>(method, path, body),
    onSuccess: async (result, { options, path }) => {
      await readAgainAfter(queryClient, path, Boolean(options?.away));
      const done = options?.done;
      if (done) toast.ok(typeof done === "function" ? done(result) : done);
      options?.onDone?.(result);
      options?.away?.(result);
    },
    onError: async (error, { options, path }) => {
      if (error.kind === "signed-out") return;
      // Worded as it is shown: the form shows the refusal beside its boxes after this, and each box's name is kept
      // once found, so the toast does not go back to the server's key when the person corrects the box.
      const named = { ...screenLabels.current, ...options?.labels };
      const found: Record<string, string> = {};
      toast.bad(() => {
        Object.assign(found, labelsShown(error.fields));
        return toldAs(error, { ...found, ...named });
      });
      // Read again what the page shows, as after a success, wherever the server answered: a refusal can itself be
      // kept on the record (a GSP exchange the portal refused, gst/gsp.py), and showed in its panel only after a
      // reload (O884). What the person typed is kept: a draft's changes stand over what is read (useDraft). Not after
      // no answer, where asking again only fails again.
      if (error.kind !== "offline") await readAgainAfter(queryClient, path);
    },
  });
  return {
    /** What happened, returned rather than read back from state, which lags a render. */
    run: (method: "POST" | "PATCH" | "DELETE" | "PUT", path: string, body?: unknown, options?: ActOptions<R>) =>
      mutation.mutateAsync({ method, path, body, options }).then(
        (data): Outcome<R> => ({ ok: true, data }),
        (error: ApiError): Outcome<R> => ({ ok: false, error }),
      ),
    pending: mutation.isPending,
  };
}

export type Outcome<R> = { ok: true; data: R } | { ok: false; error: ApiError };

/** Anything the server answers with one object (a report, an approval). */
export function useGet<T>(path: string, query?: Query, enabled = true) {
  return useQuery<T, ApiError>({
    queryKey: ["get", path, query],
    queryFn: ({ signal }) => get<T>(path, query, signal),
    enabled,
    staleTime: 5_000,
  });
}
