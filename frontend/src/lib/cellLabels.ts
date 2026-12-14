/**
 * At a phone's width a table of four columns or more is drawn one card a
 * row, each cell under its column's name (styles/app.css, "Tables on a
 * phone"). Scrolled sideways instead, a list showed a rep the number, the
 * customer and the date, and the amount was off the screen.
 *
 * The names are read here from each table's own header, so every table
 * has them, the thirty-odd written by hand as well as the shared list,
 * and a new one cannot be written without them. The shell runs this over
 * the content pane whenever it changes.
 */

/** Three columns fit a phone as a table. */
export const CARDS_FROM = 4;

/** Each column's name, from the header cell lowest over it: a header of two rows names a column by its own cell. */
export function columnNames(table: HTMLTableElement): string[] {
  const head = table.tHead;
  if (!head) return [];
  const names: string[] = [];
  const takenUntil: number[] = []; // per column, the header row a cell spanning down from above holds it through
  Array.from(head.rows).forEach((row, r) => {
    let column = 0;
    for (const cell of Array.from(row.cells)) {
      while ((takenUntil[column] ?? -1) >= r) column += 1;
      const name = (cell.textContent ?? "").trim() || cell.getAttribute("aria-label") || "";
      for (let i = 0; i < cell.colSpan; i += 1) {
        names[column + i] = name;
        takenUntil[column + i] = r + Math.max(cell.rowSpan, 1) - 1;
      }
      column += cell.colSpan;
    }
  });
  return names;
}

export function labelCells(root: ParentNode): void {
  for (const table of Array.from(root.querySelectorAll("table"))) {
    const names = columnNames(table);
    const cards = names.length >= CARDS_FROM;
    if (cards !== table.hasAttribute("data-cards")) table.toggleAttribute("data-cards", cards);
    if (!cards) continue;
    const bodies = [...Array.from(table.tBodies), ...(table.tFoot ? [table.tFoot] : [])];
    for (const body of bodies) {
      for (const row of Array.from(body.rows)) {
        let column = 0;
        for (const cell of Array.from(row.cells)) {
          // A cell across several columns (a "No lines yet.", a total's caption) is under none of them.
          const name = cell.colSpan > 1 ? "" : names[column] ?? "";
          if (cell.getAttribute("data-label") !== name) cell.setAttribute("data-label", name);
          column += cell.colSpan;
        }
      }
    }
  }
}

/** Labels `pane`'s tables now and whenever its content changes; returns the stop. */
export function keepCellsLabelled(pane: HTMLElement): () => void {
  labelCells(pane);
  // Attributes are not watched, so the labels written do not wake it again.
  const observer = new MutationObserver(() => labelCells(pane));
  observer.observe(pane, { childList: true, subtree: true, characterData: true });
  return () => observer.disconnect();
}
