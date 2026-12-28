import type { Query } from "../api/client";
import { useGet } from "../api/hooks";
import { csvText, downloadCsv } from "../lib/csv";
import { asText, type ExcelCell, type ExcelColumn, type ExcelKind } from "../lib/excel";
import { count, money, quantity } from "../lib/format";
import { useExcel } from "./useExcel";

interface Grouping { key: string; label: string }
interface SumDef { key: string; label: string; kind: "money" | "quantity" }
/**
 * A total is null where its rows are in more than one currency: amounts in two currencies are never added. In a list
 * in two currencies, `currency` names the one this group's, column's or cell's amounts are in ("" where it is in two).
 */
interface Cell { key: string; label: string; count: number; sums: Record<string, string | null>; currency?: string }
interface Group extends Cell { share: Record<string, string>; cells?: Cell[] }
interface Summary {
  by: Grouping[];
  grouped_by?: string;
  then?: string;
  sums?: SumDef[];
  rows?: Group[];
  columns?: Cell[];
  total?: { count: number; sums: Record<string, string | null>; currency?: string };
  /** The currencies the rows' amounts are in, when any is not the base; and what the person is told of them. */
  currencies?: string[];
  note?: string;
}

/** A figure the list shows (a money or quantity column), under the list's own name for it. */
export interface Figure { key: string; label: string }

const SUMMARY = "/api/web/summary/";
const MONTH = ":month";
const COUNT = "count";
/** Shown for a total whose rows are in more than one currency. */
const MIXED = "—";

/**
 * The narrowing that shows one group's rows, or null where none can: a
 * month is its first to its last day; anything else is what the list
 * narrows by, at that value. A group of rows with nothing set opens nothing.
 */
function drill(by: string, key: string): Record<string, string> | null {
  if (!key) return null;
  if (by.endsWith(MONTH)) {
    const [year, month] = key.split("-").map(Number);
    if (!year || !month) return null;
    const last = new Date(year, month, 0).getDate();
    return { from: `${key}-01`, to: `${key}-${String(last).padStart(2, "0")}` };
  }
  return { [by]: key };
}

/**
 * Bars or a line of each group's total, drawn from its share of the largest as the server worked it out (a
 * percentage at two places): a bar's height is that text, never an amount turned into a number here. A group
 * whose total is below nothing goes below the line.
 */
function Chart({ groups, measure, kind, label, shown }: {
  groups: Group[];
  measure: string;
  kind: "bar" | "line";
  label: string;
  shown: (cell: Cell) => string;
}) {
  const step = 10;
  const width = Math.max(groups.length, 1) * step;
  const shares = groups.map((group) => group.share[measure] ?? "0.00");
  const below = shares.some((share) => share.startsWith("-"));
  return (
    <figure className="chart" aria-label={`${label}, charted`}>
      <svg viewBox={`0 0 ${width} ${below ? 200 : 100}`} preserveAspectRatio="none" role="img" aria-label={label}>
        <g transform="matrix(1 0 0 -1 0 100)">
          {kind === "bar"
            ? groups.map((group, index) => {
              const share = shares[index]!;
              const negative = share.startsWith("-");
              return (
                <rect key={group.key || "—"} className="bar" x={index * step + 1} width={step - 2}
                  y={negative ? share : "0"} height={negative ? share.slice(1) : share}>
                  <title>{`${group.label}: ${shown(group)}`}</title>
                </rect>
              );
            })
            : (
              <polyline className="line" fill="none" vectorEffect="non-scaling-stroke"
                points={shares.map((share, index) => `${index * step + step / 2},${share}`).join(" ")} />
            )}
          <line className="axis" x1="0" x2={width} y1="0" y2="0" vectorEffect="non-scaling-stroke" />
        </g>
      </svg>
      <figcaption>
        <ol className="chart-labels">
          {groups.map((group) => <li key={group.key || "—"}><span>{group.label}</span> <b>{shown(group)}</b></li>)}
        </ol>
      </figcaption>
    </figure>
  );
}

/**
 * The list as it stands, grouped: pick what to group by (what the list
 * narrows by, or its month) and a second field to cross it with, and see
 * each group's count and the total of every figure the list shows, with
 * the total of all of it; crossed, a table of one figure, its rows and
 * columns totalled. Charted as bars or a line. Every total is the
 * server's, read with the list's own permission and narrowing; this only
 * shows them.
 */
export function Grouped({ title, endpoint, narrowing, by, then, show, chart, figures, narrowedAs, onChange, onDrill }: {
  title: string;
  endpoint: string;
  narrowing: Query;
  /** What it is grouped by, then by, shown and charted: kept in the list's address so a refresh or a link keeps them. */
  by: string;
  then: string;
  show: string;
  chart: string;
  /** The list's own money and quantity columns: the figures totalled, under its names. */
  figures: Figure[];
  /** The list's narrowing in words, for the workbook's About sheet. */
  narrowedAs: () => string[];
  onChange: (changes: Record<string, string | null>) => void;
  /** Open one group's rows: the list narrowed to it. */
  onDrill: (changes: Record<string, string>) => void;
}) {
  const shape = useGet<Summary>(SUMMARY, { endpoint });
  const grouped = useGet<Summary>(SUMMARY, { ...narrowing, endpoint, by, then }, Boolean(by));
  const excel = useExcel();
  const options = shape.data?.by ?? [];
  const nameOf = (key: string) => options.find((option) => option.key === key)?.label ?? key;
  const rows = grouped.data?.rows ?? [];
  const columns = grouped.data?.columns ?? [];
  const crossed = Boolean(then && grouped.data?.then);
  const summed = grouped.data?.sums ?? [];
  // The list's own figures where the server summed them, under the list's names; else every figure it summed.
  const own = figures.filter((figure) => summed.some((sum) => sum.key === figure.key));
  const sums: SumDef[] = own.length
    ? own.map((figure) => ({ key: figure.key, label: figure.label, kind: summed.find((sum) => sum.key === figure.key)!.kind }))
    : summed;
  const measure = show === COUNT || sums.some((sum) => sum.key === show) ? show : (sums[0]?.key ?? COUNT);
  const measured = sums.find((sum) => sum.key === measure);
  // An amount in a list in two currencies carries its code: 18,240.00 USD among rupee totals.
  const figure = (sum: SumDef | undefined, value: string | null | undefined, currency?: string) =>
    value === undefined ? "" : value === null ? MIXED
      : sum?.kind === "money" ? `${money(value)}${currency ? ` ${currency}` : ""}` : quantity(value);
  const shown = (cell: Cell) => (measured ? figure(measured, cell.sums[measure], cell.currency) : count(cell.count));
  const mixed = (grouped.data?.currencies?.length ?? 0) > 1;
  const measureLabel = measured?.label ?? "Count";
  // A chart compares its groups: drawn only where the server gave each a share (none of amounts in two currencies).
  const chartable = rows.every((row) => row.share[measure] !== undefined);
  const total = grouped.data?.total;
  const whole: Cell | undefined = total && { key: "", label: "Total", ...total };
  const heading = crossed ? `${title} by ${nameOf(by)} and ${nameOf(then)}` : `${title} by ${nameOf(by)}`;

  const exportCsv = () => {
    downloadCsv(heading, csvText(
      [{ key: "label", label: nameOf(by) }, { key: "count", label: "Count" }, ...sums.map((sum) => ({ key: sum.key, label: sum.label }))],
      rows.map((row) => ({ label: row.label, count: row.count, ...row.sums })),
    ));
  };
  const exportExcel = () => void excel.run(async () => {
    const figureCell = (value: string | null | undefined): ExcelCell => (value === null || value === undefined ? null : { n: value });
    // In a list in two currencies each line names its amounts' currency in a column of its own; a cell of a line in
    // two currencies, whose own differs from the line's, goes as the words it shows, its code with it.
    const coded = mixed && measured?.kind === "money";
    const amount = (cell: Cell | undefined, line = ""): ExcelCell => {
      if (cell === undefined) return null;
      if (!measured) return cell.count;
      const value = cell.sums[measure];
      if (coded && value !== null && value !== undefined && cell.currency && cell.currency !== line) {
        return figure(measured, value, cell.currency);
      }
      return figureCell(value);
    };
    const named = (currency: string | undefined): ExcelCell[] => (coded ? [currency || null] : []);
    const codedSums = mixed && sums.some((sum) => sum.kind === "money");
    const currencyColumn: ExcelColumn[] = [{ label: "Currency", kind: "text" }];
    const kind: ExcelKind = measured?.kind ?? "number";
    let head: ExcelColumn[];
    let body: ExcelCell[][];
    let foot: ExcelCell[] | null;
    if (crossed) {
      head = [{ label: nameOf(by), kind: "text" }, ...columns.map((column) => ({ label: column.label, kind })),
        { label: "Total", kind }, ...(coded ? currencyColumn : [])];
      body = rows.map((row) => [row.label,
        ...columns.map((column) => amount(row.cells?.find((cell) => cell.key === column.key), row.currency)),
        amount(row, row.currency), ...named(row.currency)]);
      foot = ["Total", ...columns.map((column) => amount(column, whole?.currency)), amount(whole, whole?.currency),
        ...named(whole?.currency)];
    } else {
      head = [{ label: nameOf(by), kind: "text" }, { label: "Count", kind: "number" },
        ...sums.map((sum) => ({ label: sum.label, kind: sum.kind })), ...(codedSums ? currencyColumn : [])];
      body = rows.map((row) => [row.label, row.count, ...sums.map((sum) => figureCell(row.sums[sum.key])),
        ...(codedSums ? [row.currency || null] : [])]);
      foot = whole ? ["Total", whole.count, ...sums.map((sum) => figureCell(whole.sums[sum.key])),
        ...(codedSums ? [whole.currency || null] : [])] : null;
    }
    // Named as what it is a download of: the summary of the list, read again with the screen's grouping, its figures
    // looked for in that answer. Named as the list, its group rows were not the list's rows (O855).
    return { endpoint: SUMMARY, query: asText({ ...narrowing, endpoint, by, then }), title: heading, columns: head, rows: body, foot,
      narrowing: narrowedAs(),
      notes: [...(crossed ? [`Each cell is the ${measureLabel.toLowerCase()} of the rows in both its row and its column.`] : []),
        ...(grouped.data?.note ? [grouped.data.note] : [])] };
  });

  return (
    <section className="grouped" aria-label={`${title}, grouped`}>
      <div className="row-actions">
        <label>
          Group by{" "}
          <select aria-label="Group by" value={by}
            onChange={(event) => onChange({ group: event.target.value || "*", then: event.target.value && event.target.value !== then ? then || null : null })}>
            <option value="">—</option>
            {options.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
          </select>
        </label>
        {by && (
          <label>
            then by{" "}
            <select aria-label="Then by" value={then} onChange={(event) => onChange({ then: event.target.value || null })}>
              <option value="">—</option>
              {options.filter((option) => option.key !== by).map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
            </select>
          </label>
        )}
        {rows.length > 0 && (crossed || chart) && (
          <label>
            Showing{" "}
            <select aria-label="Showing" value={measure} onChange={(event) => onChange({ show: event.target.value })}>
              <option value={COUNT}>Count</option>
              {sums.map((sum) => <option key={sum.key} value={sum.key}>{sum.label}</option>)}
            </select>
          </label>
        )}
        {rows.length > 0 && (
          <label>
            Chart{" "}
            <select aria-label="Chart" value={chart} onChange={(event) => onChange({ chart: event.target.value || null })}>
              <option value="">None</option>
              <option value="bar">Bars</option>
              <option value="line">Line</option>
            </select>
          </label>
        )}
        {rows.length > 0 && !crossed && <button type="button" className="btn" onClick={exportCsv}>CSV</button>}
        {rows.length > 0 && <button type="button" className="btn" disabled={excel.busy} onClick={exportExcel}>Excel</button>}
        {grouped.error && <p className="form-error" role="alert">{grouped.error.messages.join(" ")}</p>}
      </div>
      {by && rows.length > 0 && grouped.data?.note && <p className="muted currency-note">{grouped.data.note}</p>}
      {by && rows.length > 0 && !crossed && (
        <table className="data">
          <thead>
            <tr>
              <th>{nameOf(by)}</th>
              <th className="num">Count</th>
              {sums.map((sum) => <th key={sum.key} className="num">{sum.label}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key || "—"}>
                <td>{drill(by, row.key)
                  ? <button type="button" className="link" onClick={() => onDrill(drill(by, row.key)!)}>{row.label}</button>
                  : row.label}</td>
                <td className="num">{count(row.count)}</td>
                {sums.map((sum) => <td key={sum.key} className="num">{figure(sum, row.sums[sum.key], row.currency)}</td>)}
              </tr>
            ))}
          </tbody>
          {whole && (
            <tfoot>
              <tr>
                <th scope="row">Total</th>
                <td className="num">{count(whole.count)}</td>
                {sums.map((sum) => <td key={sum.key} className="num">{figure(sum, whole.sums[sum.key], whole.currency)}</td>)}
              </tr>
            </tfoot>
          )}
        </table>
      )}
      {crossed && rows.length > 0 && (
        <table className="data pivot" aria-label={`${measureLabel} by ${nameOf(by)} and ${nameOf(then)}`}>
          <thead>
            <tr>
              <th>{nameOf(by)}</th>
              {columns.map((column) => (
                <th key={column.key || "—"} className="num">{drill(then, column.key)
                  ? <button type="button" className="link" onClick={() => onDrill(drill(then, column.key)!)}>{column.label}</button>
                  : column.label}</th>
              ))}
              <th className="num">Total</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key || "—"}>
                <th scope="row">{drill(by, row.key)
                  ? <button type="button" className="link" onClick={() => onDrill(drill(by, row.key)!)}>{row.label}</button>
                  : row.label}</th>
                {columns.map((column) => {
                  const cell = row.cells?.find((each) => each.key === column.key);
                  const across = drill(by, row.key);
                  const down = drill(then, column.key);
                  return (
                    <td key={column.key || "—"} className="num">
                      {cell === undefined ? "" : across && down
                        ? <button type="button" className="link" onClick={() => onDrill({ ...across, ...down })}>{shown(cell)}</button>
                        : shown(cell)}
                    </td>
                  );
                })}
                <td className="num">{shown(row)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row">Total</th>
              {columns.map((column) => <td key={column.key || "—"} className="num">{shown(column)}</td>)}
              <td className="num">{whole ? shown(whole) : ""}</td>
            </tr>
          </tfoot>
        </table>
      )}
      {by && rows.length > 0 && (chart === "bar" || chart === "line") && (chartable
        ? <Chart groups={rows} measure={measure} kind={chart} label={`${measureLabel} by ${nameOf(by)}`} shown={shown} />
        : <p className="muted">Not charted: the {measureLabel.toLowerCase()} of these rows is in more than one currency. Chart the count, or group by currency.</p>
      )}
      {by && grouped.data && rows.length === 0 && <p className="muted">Nothing to group.</p>}
    </section>
  );
}
