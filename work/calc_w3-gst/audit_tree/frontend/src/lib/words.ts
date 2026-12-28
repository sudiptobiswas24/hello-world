/**
 * One of what a screen lists, named from the list's own label: "New leave policy" from "Leave policies". Stripping a
 * last "s" made "New leave policie", "New logins and role" and "New opportunitie", and the palette found none of them
 * by the word typed (hr9).
 */

/** Where the words naming the thing end: "Units | of measure", "Material | the customer sends". */
const AFTER_THE_NAME = new Set(["of", "for", "by", "the", "to", "in", "from", "on", "at", "with"]);

/** Initials (GST, TDS, PAN, ABC/XYZ) are written as they are. */
const initials = (word: string) => (word.match(/[A-Z]/g)?.length ?? 0) >= 2;

/** One word made singular: policies, passes, taxes, indices, orders; a word that is not plural as it is. */
export function singularWord(word: string): string {
  if (initials(word)) return word;
  const lower = word.toLowerCase();
  if (lower === "indices") return "index";
  if (/[^aeiou]ies$/.test(lower)) return `${lower.slice(0, -3)}y`;
  if (/(ss|x|z|ch|sh)es$/.test(lower)) return lower.slice(0, -2);
  if (/(ss|us|is)$/.test(lower)) return lower;
  return lower.replace(/s$/, "");
}

/**
 * One of what a screen lists, as said after "New" in the palette: the screen's own name for one (registry.ts
 * `singular`) where its label does not make one ("Calls and visits" is a call or a visit, "Logins and roles" a login,
 * "Gate register" a vehicle visit), else one made from its label.
 */
export function oneOf(screen: { label: string; singular?: string }): string {
  return screen.singular ?? singular(screen.label);
}

/** One row of a list labelled `label`, in lower case as it is said after "New". */
export function singular(label: string): string {
  const words = label.split(/\s+/).filter(Boolean);
  const stop = words.findIndex((word, index) => index > 0 && AFTER_THE_NAME.has(word.toLowerCase()));
  const name = stop === -1 ? words : words.slice(0, stop);
  const rest = stop === -1 ? [] : words.slice(stop);
  // Each of "Calls and visits" is one: a call and a visit. "Full and final settlements" is one settlement.
  const said = name.map((word, index) => {
    const last = index === name.length - 1 || ["and", "or"].includes(name[index + 1]!.toLowerCase());
    return last ? singularWord(word) : initials(word) ? word : word.toLowerCase();
  });
  return [...said, ...rest.map((word) => (initials(word) ? word : word.toLowerCase()))].join(" ");
}
