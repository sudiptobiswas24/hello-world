import { useState } from "react";

import { ApiError, download } from "../api/client";
import { EXPORT, type ExcelBook } from "../lib/excel";
import { useToast } from "../shell/Toasts";

/**
 * A screen's Excel download: the book is made when asked (a list reads every page first), sent to the one export
 * path, and the file saved. What is refused is said in a toast, in the server's words; `busy` holds the button.
 */
export function useExcel() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (book: () => Promise<ExcelBook | string>) => {
    setBusy(true);
    try {
      const made = await book();
      if (typeof made === "string") {
        toast.bad(made);
        return;
      }
      toast.ok(`Downloaded ${await download(EXPORT, made)}`);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (error.kind !== "signed-out") toast.bad(error.messages.join(" "));
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}
