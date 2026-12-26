import { ApiError } from "../api/client";
import { t } from "../lib/i18n";

const TITLES: Record<string, string> = {
  offline: "Cannot reach the server",
  forbidden: "Not allowed",
  "not-found": "Not found",
  invalid: "Refused",
  conflict: "Changed by someone else",
  server: "The server ran into a problem",
  "signed-out": "Signing you in again",
};

/**
 * Whether asking again could answer differently: the network, a fault on the server, or someone else's change. Not
 * a refusal of what was asked, nor a record that is not there, nor what this person may not do: "Try again" was
 * offered under a settlement's refusal that only opening the year could change (hr12).
 */
export function mayTryAgain(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  return error.kind === "offline" || error.kind === "server" || error.kind === "conflict";
}

/** What went wrong, in the server's own words where it gave them, and a way on. */
export function ErrorPanel({ error, retry }: { error: unknown; retry?: () => void }) {
  const api = error instanceof ApiError ? error : null;
  const title = t(api ? TITLES[api.kind] ?? "Something went wrong" : "Something went wrong");
  const messages = api
    ? api.messages
    : [t("The screen ran into a problem it did not expect. Reload the page; if it happens again, tell the administrator.")];
  return (
    <div className="error-panel" role="alert">
      <h2>{title}</h2>
      {messages.map((message) => <p key={message}>{message}</p>)}
      {retry && mayTryAgain(error) && (
        <button type="button" onClick={retry}>{t("Try again")}</button>
      )}
    </div>
  );
}
