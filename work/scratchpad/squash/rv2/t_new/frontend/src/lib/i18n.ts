import { HINDI } from "./i18n.hi";

/**
 * The language the application speaks to the person, chosen by them and kept on the server
 * (apps/core/preferences.py, /api/core/me/ "language"). Read once when the application opens, as the plant's
 * time zone is, and the whole application drawn again when it changes (auth/me.tsx).
 *
 * `t(text)` is the shell's and the shared components' words in the chosen language: the English is the key, so a
 * word with no Hindi yet reads in English rather than as a code, and a screen that has not asked t() is English.
 * A value goes in by name: t("Notifications, {n} unread", { n: "3" }). Screens' own words stay English for now.
 */
export type Language = "en" | "hi";

export const LANGUAGES: [Language, string][] = [["en", "English"], ["hi", "हिन्दी"]];

const CATALOGUES: Record<Language, Record<string, string>> = { en: {}, hi: HINDI };

let current: Language = "en";

export function setLanguage(language: string | null | undefined): void {
  current = language === "hi" ? "hi" : "en";
  if (typeof document !== "undefined") document.documentElement.lang = current;
}

export function language(): Language {
  return current;
}

export function t(text: string, values?: Record<string, string | number>): string {
  const said = CATALOGUES[current][text] ?? text;
  if (!values) return said;
  return said.replace(/\{(\w+)\}/g, (whole, name: string) => (name in values ? String(values[name]) : whole));
}
