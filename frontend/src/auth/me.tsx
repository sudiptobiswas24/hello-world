import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, type ReactNode } from "react";

import { get } from "../api/client";
import { setPlantTimeZone } from "../lib/format";
import { setLanguage } from "../lib/i18n";

export interface Me {
  id: number;
  username: string;
  name: string;
  is_superuser: boolean;
  roles: string[];
  permissions: string[];
  company: string;
  /** The plant's time zone: what "today" means on every screen, as it does on the server. */
  time_zone: string;
  /** The employee this login is (hr), or null: what "my leave" means. */
  employee?: number | null;
  employee_name?: string;
  /** Whether this login signs in with a code from a phone, and whether it must (apps/core/second_factor.py). */
  second_factor?: { enrolled: boolean; required: boolean };
  /** When the session ends (apps/core/session_limits.py). */
  session?: { idle_seconds: number; ends_in_seconds: number };
  /** The language the shell speaks to this person in, chosen by them and kept on the server (lib/i18n.ts). */
  language?: string;
}

interface Access {
  me: Me;
  /** Whether this person holds the permission ("sales.view_invoice"). */
  can: (permission: string) => boolean;
  /** Whether they hold any of them. */
  canAny: (permissions: readonly string[]) => boolean;
}

const AccessContext = createContext<Access | null>(null);

/**
 * Who is signed in, read once when the application opens and kept.
 *
 * It decides what is offered, never what is allowed: the server checks
 * every request against the same permissions whatever is shown here.
 */
export function AccessProvider({ children, fallback }: { children: ReactNode; fallback: ReactNode }) {
  const { data, error } = useQuery({
    queryKey: ["me"],
    queryFn: ({ signal }) => get<Me>("/api/core/me/", undefined, signal),
    staleTime: 5 * 60_000,
    retry: 1,
  });
  if (error) throw error;
  if (!data) return <>{fallback}</>;
  setPlantTimeZone(data.time_zone);
  setLanguage(data.language);
  const held = new Set(data.permissions);
  const can = (permission: string) => data.is_superuser || held.has(permission);
  const value: Access = { me: data, can, canAny: (list) => list.some(can) };
  // Keyed by the language: a new choice draws the whole application again in it, every t() asked afresh.
  return <AccessContext.Provider key={data.language ?? "en"} value={value}>{children}</AccessContext.Provider>;
}

export function useAccess(): Access {
  const access = useContext(AccessContext);
  if (!access) throw new Error("useAccess outside AccessProvider");
  return access;
}
