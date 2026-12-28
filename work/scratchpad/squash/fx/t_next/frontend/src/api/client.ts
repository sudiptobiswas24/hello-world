/**
 * Every conversation with the server goes through here.
 *
 * Same origin as the page, so the session cookie that signed the person
 * in travels with each request by itself. Django refuses a write without
 * the CSRF token from its cookie; every write sends it. Whatever goes
 * wrong comes back as one ApiError a screen can show, never a raw
 * response or a stack trace.
 */

export type FieldErrors = Record<string, string[]>;

export type ErrorKind =
  | "offline" // the request never reached the server
  | "signed-out" // the session ended; the browser is on its way to sign in
  | "forbidden" // signed in, but this person may not do this
  | "not-found"
  | "invalid" // the server refused the input, and said why
  | "conflict"
  | "server"; // the server failed; nothing the person did

export class ApiError extends Error {
  readonly status: number;
  readonly kind: ErrorKind;
  readonly messages: string[];
  readonly fields: FieldErrors;
  /** What the server said about no one box, kept apart so the rest can be said again under a form's own names. */
  readonly general: string[];

  constructor(status: number, kind: ErrorKind, messages: string[], fields: FieldErrors = {}, general: string[] = messages) {
    super(messages[0] ?? kind);
    this.name = "ApiError";
    this.status = status;
    this.kind = kind;
    this.messages = messages;
    this.fields = fields;
    this.general = general;
  }
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function csrfToken(cookies: string = document.cookie): string {
  const match = cookies.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1] ?? "") : "";
}

export type Query = Record<string, string | number | boolean | null | undefined>;

export function withQuery(path: string, query?: Query): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === "") continue;
    params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `${path}${path.includes("?") ? "&" : "?"}${text}` : path;
}

/**
 * DRF says what is wrong in several shapes: {"detail": "..."}, a list of
 * sentences, {"field": ["..."]}, and nested lists for document lines.
 * Flattened to sentences to show and a map from field path to sentences,
 * so a form can put each next to the box it is about.
 */
export function readErrors(body: unknown): { messages: string[]; fields: FieldErrors; general: string[] } {
  const general: string[] = [];
  const fields: FieldErrors = {};
  const walk = (value: unknown, path: string) => {
    if (value === null || value === undefined) return;
    if (typeof value === "string") {
      if (!path || path === "detail") general.push(value);
      else (fields[path] ??= []).push(value);
      return;
    }
    if (Array.isArray(value)) {
      value.forEach((item, index) => {
        const nested = typeof item === "object" && item !== null;
        walk(item, nested ? `${path}[${index}]` : path);
      });
      return;
    }
    if (typeof value === "object") {
      for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
        walk(item, path ? `${path}.${key}` : key);
      }
    }
  };
  walk(body, "");
  return { messages: sentences(general, fields), fields, general };
}

/**
 * A refusal as sentences: what is about no one box as it is, the rest after the box's name. The form's own name for
 * it where the form gives one (acct4, hr10, inv6): a prepaid's toast said "Held in:" and "Release account:" where the
 * form says "Waits in" and "Released to", and an indent's "Indent date:" where it says "Date". Else the server's key
 * made readable. non_field_errors is about the whole form: said as it is, and kept under fields too, so a form can
 * show it above its boxes.
 */
export function sentences(general: string[], fields: FieldErrors, labels: Record<string, string> = {}): string[] {
  const said = [...general];
  for (const [path, list] of Object.entries(fields)) {
    for (const message of list) said.push(path === "non_field_errors" ? message : `${labels[path] ?? labelFor(path)}: ${message}`);
  }
  return said;
}

/** What to tell the person about a failure, under the form's own names for its boxes where it gives them. */
export function toldAs(error: ApiError, labels?: Record<string, string>): string {
  return (labels && Object.keys(error.fields).length ? sentences(error.general, error.fields, labels) : error.messages).join(" ");
}

function labelFor(path: string): string {
  return path
    .replace(/\[(\d+)\]/g, (_, index: string) => ` ${Number(index) + 1}`)
    .replace(/[._]/g, " ")
    .replace(/^\w/, (c) => c.toUpperCase());
}

const PLAIN: Record<number, string> = {
  404: "That is not here any more. It may have been deleted, or the address is wrong.",
  405: "The server does not allow that here.",
  409: "Someone else changed this at the same time. Reload and try again.",
  413: "That is too large to send.",
  429: "Too many attempts. Wait a little and try again.",
};

const SERVER =
  "Something went wrong on the server. It has been logged. Try again, and tell the administrator if it keeps happening.";

/** The reference the server logged the failure under (apps/core/errors.py), to quote when asking for help. */
function errorRef(body: unknown): string {
  if (!body || typeof body !== "object") return "";
  const ref = (body as { error_id?: unknown }).error_id;
  return typeof ref === "string" ? ref : "";
}

let signingIn = false;

/** Said just before the page goes to sign in: whatever is being typed is kept in the browser first (useDraft). */
export const SIGNING_IN = "erp:signing-in";

function sendToSignIn(): void {
  if (signingIn) return;
  signingIn = true;
  window.dispatchEvent(new Event(SIGNING_IN));
  const here = window.location.pathname + window.location.search;
  window.location.assign(`/accounts/login/?next=${encodeURIComponent(here)}`);
}

// The last time this page asked the server anything on the person's behalf: the session's idle clock
// (apps/core/session_limits.py) runs from the same moment, so the warning can say how long is left.
let lastActivity = Date.now();
export function lastActive(): number {
  return lastActivity;
}

/**
 * A 403 means one of two things, and DRF answers both the same way: the
 * session ended, or this person may not. Asking who is signed in tells
 * them apart without guessing from the wording.
 */
async function stillSignedIn(): Promise<boolean> {
  try {
    const response = await fetch("/api/core/me/", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    return response.ok;
  } catch {
    return true; // offline: not a reason to throw away the page
  }
}

export interface Reply<T> {
  data: T;
  headers: Headers;
  status: number;
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  query?: Query;
  signal?: AbortSignal;
  /** Only asking how long the session has: not a sign the person is there, so it keeps nothing open. */
  check?: boolean;
}

function asked(path: string, options: RequestOptions): Promise<Response> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers: Record<string, string> = { Accept: "application/json" };
  const form = options.body instanceof FormData;
  if (options.body !== undefined && !form) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) headers["X-CSRFToken"] = csrfToken();
  if (options.check) headers["X-Session-Check"] = "1";
  else lastActivity = Date.now();

  return fetch(withQuery(path, options.query), {
    method,
    headers,
    credentials: "same-origin",
    body: options.body === undefined ? undefined : form ? (options.body as FormData) : JSON.stringify(options.body),
    signal: options.signal,
  }).catch((error: unknown) => {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "offline", [
      "The server could not be reached. Check the network connection and try again.",
    ]);
  });
}

async function bodyOf(response: Response): Promise<unknown> {
  if (response.status === 204) return null;
  const type = response.headers.get("Content-Type") ?? "";
  const text = await response.text();
  if (text && type.includes("json")) {
    try {
      return JSON.parse(text);
    } catch {
      return null;
    }
  }
  return text;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<Reply<T>> {
  const response = await asked(path, options);
  const body = await bodyOf(response);
  if (response.ok) return { data: body as T, headers: response.headers, status: response.status };
  return refused(response.status, body);
}

/** A file the server makes (an Excel workbook), handed to the browser to save under the name the server gave it. */
export async function download(path: string, body: unknown): Promise<string> {
  const response = await asked(path, { method: "POST", body });
  if (!response.ok) return refused(response.status, await bodyOf(response));
  const named = (response.headers.get("Content-Disposition") ?? "").match(/filename="([^"]+)"/);
  const name = named?.[1] ?? "download";
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return name;
}

/** Whatever went wrong, as the one ApiError a screen shows. */
async function refused(status: number, body: unknown): Promise<never> {
  if (status === 401 || status === 403) {
    if (status === 401 || !(await stillSignedIn())) {
      sendToSignIn();
      throw new ApiError(status, "signed-out", ["Your session has ended. Taking you to sign in."]);
    }
    const { messages } = readErrors(body);
    throw new ApiError(status, "forbidden", messages.length ? messages : ["You do not have permission to do that."]);
  }
  if (status >= 500) {
    const ref = errorRef(body);
    throw new ApiError(status, "server", [ref ? `${SERVER} Quote its reference, ${ref}.` : SERVER]);
  }
  if (status === 400) {
    const { messages, fields, general } = readErrors(body);
    throw new ApiError(status, "invalid", messages.length ? messages : ["The server refused that."], fields,
      messages.length ? general : ["The server refused that."]);
  }
  const kind: ErrorKind = status === 404 ? "not-found" : status === 409 ? "conflict" : "invalid";
  const { messages } = readErrors(body);
  throw new ApiError(status, kind, messages.length ? messages : [PLAIN[status] ?? `The server answered ${status}.`]);
}

export async function get<T>(path: string, query?: Query, signal?: AbortSignal): Promise<T> {
  return (await request<T>(path, { query, signal })).data;
}

export async function send<T>(method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<T> {
  return (await request<T>(path, { method, body })).data;
}

export interface Page<T> {
  rows: T[];
  total: number;
  page: number;
  pageSize: number;
}

/**
 * One page of a list. The server sends the rows as the body and the
 * count in X-Total-Count; a list it does not page (a short master list)
 * has no header, and its length is the count.
 */
export async function list<T>(path: string, query?: Query, signal?: AbortSignal): Promise<Page<T>> {
  const reply = await request<T[]>(path, { query, signal });
  const rows = Array.isArray(reply.data) ? reply.data : [];
  const header = reply.headers.get("X-Total-Count");
  const total = header === null ? rows.length : Number(header);
  return {
    rows,
    total: Number.isFinite(total) ? total : rows.length,
    page: Number(reply.headers.get("X-Page") ?? 1) || 1,
    pageSize: Number(reply.headers.get("X-Page-Size") ?? rows.length) || rows.length,
  };
}

export function resetSignInForTests(): void {
  signingIn = false;
}
