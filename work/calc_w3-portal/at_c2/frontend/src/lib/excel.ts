/**
 * What a screen shows, as the cells of an Excel workbook (apps/web/export.py writes it).
 *
 * Each cell says what it holds, so Excel gets a number where the screen shows an amount, a date where it shows a
 * day, and text where it shows words or a code: {n: "1250.50"} a figure, sent as the exact text the server gave
 * (never through Number()), {d: "2026-03-01"} a day, {t: "..."} a moment, a string text. A column the screen
 * draws its own way (a render) goes as the words it draws ("Draft" where a number is still to come), unless what
 * it draws is only the server's value formatted (date(), money()), when it goes as that value, typed.
 */
import { isValidElement, type ReactNode } from "react";

import type { Query } from "../api/client";
import { date, dateTime, money, quantity, rate } from "./format";

export type ExcelCell = string | number | boolean | null | { n: string } | { d: string } | { t: string };
export type ExcelKind = "text" | "status" | "money" | "quantity" | "number" | "date" | "moment";

export interface ExcelColumn {
  label: string;
  kind: ExcelKind;
  /** The field of the list's rows the column shows: the server compares each cell with that field (O855). */
  key?: string;
}

/** A screen's column, as ListView and ReportView declare them. */
export interface ShownColumn<T> {
  key: string;
  label: string;
  kind?: string;
  render?: (row: T) => ReactNode;
}

/** What the export path is asked: the screen's list or report, read again as the person before a byte is written. */
export interface ExcelBook {
  endpoint: string;
  query: Record<string, string>;
  title: string;
  columns: ExcelColumn[];
  rows: ExcelCell[][];
  /** A list's rows by their ids, in the order of `rows`: the server reads the list again and compares (O855). */
  ids?: unknown[];
  foot?: ExcelCell[] | null;
  narrowing?: string[];
  notes?: string[];
}

export const EXPORT = "/api/web/export/";
/** As many rows as one download holds (MOST_ROWS in apps/web/export.py). */
export const MOST_ROWS = 20_000;

const FIGURE = /^-?\d+(\.\d+)?$/;
const POINTED = /^-?\d+\.\d+$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MOMENT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

/** The words a drawn cell shows: its text, through the elements around it (a link, a pill). */
export function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map((child) => textOf(child as ReactNode)).join("");
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

/** A value as the server sent it, typed by its shape: a day, a moment, a figure with a point, else text. */
export function rawCell(value: unknown): ExcelCell {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string") {
    if (DAY.test(value)) return { d: value };
    if (MOMENT.test(value)) return { t: value };
    // A figure the server sent as exact text, with its point; "0012" and a GSTIN stay text.
    if (POINTED.test(value)) return { n: value };
    return value;
  }
  if (Array.isArray(value)) return value.map((item) => (typeof item === "object" ? JSON.stringify(item) : String(item))).join("; ");
  return JSON.stringify(value);
}

/**
 * Whether `text` is only `raw` formatted the way the screens format figures. Shown as its own bare text, it is a
 * figure only with a point: "0012" drawn as itself is a code, and would lose its zeros as a number.
 */
function formattedFigure(raw: string, text: string): boolean {
  if (text === raw) return POINTED.test(raw);
  return text === money(raw) || text === quantity(raw) || text === rate(raw);
}

/** One cell of a row, as its column shows it. */
export function excelCell<T>(column: ShownColumn<T>, row: T): ExcelCell {
  const raw = (row as Record<string, unknown>)[column.key];
  const shown = column.render ? column.render(row) : undefined;
  const drawn = (fallback: ExcelCell) => {
    if (!column.render) return fallback;
    const text = textOf(shown);
    return text === "" && typeof shown !== "string" ? fallback : text || null;
  };
  switch (column.kind) {
    case "money":
    case "quantity":
      if (typeof raw === "number" && Number.isFinite(raw)) return raw;
      if (typeof raw === "string" && FIGURE.test(raw)) return { n: raw };
      return drawn(rawCell(raw));
    case "date":
      if (typeof raw === "string" && DAY.test(raw.slice(0, 10))) return { d: raw.slice(0, 10) };
      return drawn(rawCell(raw));
    case "status":
      return drawn(raw === null || raw === undefined || raw === "" ? null : String(raw).replace(/_/g, " "));
    default:
      break;
  }
  if (!column.render) return rawCell(raw);
  if (typeof shown === "string" || typeof shown === "number") {
    const text = String(shown);
    if (typeof raw === "string") {
      if (DAY.test(raw) && text === date(raw)) return { d: raw };
      if (MOMENT.test(raw) && text === dateTime(raw)) return { t: raw };
      if (FIGURE.test(raw) && formattedFigure(raw, text)) return { n: raw };
    }
    if (typeof raw === "number" && text === String(raw)) return raw;
    return text === "" ? null : text;
  }
  return drawn(rawCell(raw));
}

/** What a column holds, for the workbook's widths: its declared kind, else text. */
function kindOf(kind: string | undefined): ExcelKind {
  return kind === "money" || kind === "quantity" || kind === "date" || kind === "status" ? kind : "text";
}

/** A total under a column, as the screen wrote it ("1,525.50"): a figure where it is one, else its words. */
export function footCell(text: string | null | undefined): ExcelCell {
  if (text === null || text === undefined || text === "") return null;
  const bare = text.replace(/,/g, "");
  return FIGURE.test(bare) ? { n: bare } : text;
}

/**
 * The columns and rows of a screen, as cells. Columns a screen keeps for its own buttons (keys starting "_") are
 * left out, as the CSV leaves them out. Rows in a currency that is not the base (a USD invoice) carry it in a
 * column of their own, or their amounts would read as rupees (O611).
 */
export function sheetOf<T>(columns: ShownColumn<T>[], rows: T[]): { columns: ExcelColumn[]; rows: ExcelCell[][]; notes: string[]; kept: ShownColumn<T>[] } {
  const kept = columns.filter((column) => !column.key.startsWith("_"));
  const cells = rows.map((row) => kept.map((column) => excelCell(column, row)));
  const sheet = kept.map((column) => ({ label: column.label || column.key, kind: kindOf(column.kind), key: column.key }));
  const foreign = kept.some((column) => column.kind === "money")
    && rows.some((row) => Boolean((row as Record<string, unknown>).foreign_currency));
  if (!foreign) return { columns: sheet, rows: cells, notes: [], kept };
  return {
    columns: [...sheet, { label: "Currency", kind: "text", key: "foreign_currency" }],
    rows: cells.map((line, index) => [...line, ((rows[index] as Record<string, unknown>).foreign_currency as string) || null]),
    notes: ["Amounts are in the company's own currency, except on rows whose Currency column names another."],
    kept,
  };
}

/** A screen's query as text, what the export path reads the list or report with again. */
export function asText(query: Query): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === "") continue;
    out[key] = String(value);
  }
  return out;
}
