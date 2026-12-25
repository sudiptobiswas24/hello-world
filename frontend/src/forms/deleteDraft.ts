import { useState } from "react";
import { flushSync } from "react-dom";
import { useNavigate } from "react-router";
import type { Outcome } from "../api/hooks";

type Run = (method: "DELETE", path: string, body?: unknown, options?: { done: string }) => Promise<Outcome<unknown>>;

/**
 * Deleting a draft that was never posted, from its document screen (the model refuses a posted one): asked once,
 * drawn as gone before the request leaves, then back to the list. Closing the question refocuses the window, which
 * reads the screen's live queries again, and the record's read raced the delete into a 404; the screen gives
 * useRecord no id while `gone`. One for the bill and the invoice screens (gst8), so a fix to one is a fix to both.
 */
export function useDeleteDraft(run: Run, list: string) {
  const navigate = useNavigate();
  const [gone, setGone] = useState(false);
  const remove = async (path: string, noun: string) => {
    if (!window.confirm(`Delete this draft ${noun}? It was never posted; nothing else changes.`)) return;
    flushSync(() => setGone(true));
    const outcome = await run("DELETE", path, undefined, { done: "Draft deleted" });
    if (outcome.ok) navigate(list, { replace: true });
    else setGone(false);
  };
  return { gone, remove };
}
