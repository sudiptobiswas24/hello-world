import { afterEach, describe, expect, it } from "vitest";

import { readdirSync, readFileSync, statSync } from "node:fs";

import { GROUPS } from "../app/groups";
import { MODULES } from "../app/registry";
import { HINDI } from "./i18n.hi";
import { language, setLanguage, t } from "./i18n";

const SRC = `${process.cwd()}/src`;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = `${dir}/${name}`;
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

/** Every word asked of t() by its English, as the source writes it. */
function asked(): Map<string, string> {
  const found = new Map<string, string>();
  for (const path of sources(SRC)) {
    for (const match of readFileSync(path, "utf8").matchAll(/\bt\("((?:[^"\\]|\\.)*)"/g)) {
      found.set(JSON.parse(`"${match[1]}"`) as string, path.slice(SRC.length + 1));
    }
  }
  return found;
}

const names = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]).sort();

afterEach(() => setLanguage("en"));

describe("the Hindi catalogue", () => {
  it("has every word the shell and the shared components ask for", () => {
    const words = asked();
    expect(words.size).toBeGreaterThan(60);
    const missing = [...words].filter(([word]) => !(word in HINDI)).map(([word, where]) => `${where}: ${word}`);
    expect(missing).toEqual([]);
  });

  it("names every module and every menu of a module's screens", () => {
    const navigation = [...MODULES.map((module) => module.label),
      ...Object.values(GROUPS).flatMap((groups) => groups.map(([label]) => label)), "Other"];
    expect(navigation.filter((label) => !(label in HINDI))).toEqual([]);
  });

  it("names the error panel's titles", () => {
    const panel = readFileSync(`${SRC}/shell/ErrorPanel.tsx`, "utf8");
    const titles = [...(panel.match(/const TITLES[^}]*\}/s)?.[0] ?? "").matchAll(/: "([^"]+)"/g)].map((match) => match[1]!);
    expect(titles.length).toBe(7);
    expect([...titles, "Something went wrong"].filter((title) => !(title in HINDI))).toEqual([]);
  });

  it("keeps the names of the values each word takes", () => {
    const differ = Object.entries(HINDI).filter(([english, hindi]) => names(english).join() !== names(hindi).join());
    expect(differ).toEqual([]);
  });
});

describe("t()", () => {
  it("speaks English until Hindi is chosen, and Hindi after", () => {
    expect(language()).toBe("en");
    expect(t("Save")).toBe("Save");
    setLanguage("hi");
    expect(language()).toBe("hi");
    expect(t("Save")).toBe("सहेजें");
    expect(t("Notifications, {n} unread", { n: "3" })).toBe("सूचनाएँ, 3 अनपढ़ी");
  });

  it("says a word with no Hindi yet in English, values put in by name", () => {
    setLanguage("hi");
    expect(t("A screen's own words, {n} of them", { n: 2 })).toBe("A screen's own words, 2 of them");
  });

  it("takes a language it does not speak as English", () => {
    setLanguage("fr");
    expect(language()).toBe("en");
    expect(t("Save")).toBe("Save");
  });
});
