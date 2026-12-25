import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";

import { useLabelsShown } from "../api/labels";

type Tone = "ok" | "bad";
/**
 * What a toast says: words, or words worked out as it is shown. A refusal is worded so (useAct), since the names of
 * the boxes it is about are known only once the form has shown it beside them (api/labels.ts).
 */
type Said = string | (() => string);

interface Toast {
  id: number;
  tone: Tone;
  text: Said;
}

interface Toaster {
  ok: (text: Said) => void;
  bad: (text: Said) => void;
}

const ToastContext = createContext<Toaster | null>(null);

/**
 * Short notes that something happened ("Invoice INV-2026-00012 posted")
 * or did not. Read out by screen readers; gone after a few seconds, or a
 * little longer for a refusal, which needs reading.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const next = useRef(1);
  const push = useCallback((tone: Tone, text: Said) => {
    const id = next.current++;
    setToasts((all) => [...all.slice(-3), { id, tone, text }]);
    window.setTimeout(() => setToasts((all) => all.filter((toast) => toast.id !== id)), tone === "ok" ? 3500 : 8000);
  }, []);
  const value = useMemo<Toaster>(() => ({ ok: (text) => push("ok", text), bad: (text) => push("bad", text) }), [push]);
  return (
    <ToastContext.Provider value={value}>
      {children}
      <ToastList toasts={toasts} dismiss={(id) => setToasts((all) => all.filter((t) => t.id !== id))} />
    </ToastContext.Provider>
  );
}

function ToastList({ toasts, dismiss }: { toasts: Toast[]; dismiss: (id: number) => void }) {
  // Read again whenever a box starts showing a refusal, so a refusal's toast takes up the box's name.
  useLabelsShown();
  return (
    <div className="toasts" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className={`toast toast-${toast.tone}`}>
          {typeof toast.text === "function" ? toast.text() : toast.text}
          <button type="button" aria-label="Dismiss" onClick={() => dismiss(toast.id)}>×</button>
        </div>
      ))}
    </div>
  );
}

export function useToast(): Toaster {
  const toaster = useContext(ToastContext);
  if (!toaster) throw new Error("useToast outside ToastProvider");
  return toaster;
}
