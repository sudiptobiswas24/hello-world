import { describe, expect, it } from "vitest";

import { columnNames, keepCellsLabelled, labelCells } from "./cellLabels";

function pane(html: string): HTMLElement {
  const element = document.createElement("main");
  element.innerHTML = html;
  return element;
}

const labels = (row: Element | undefined) => Array.from(row?.children ?? []).map((cell) => cell.getAttribute("data-label"));

const ORDERS = `<table>
  <thead><tr><th class="sortable"><button>Number<span class="arrow"></span></button></th><th>Customer</th>
    <th>Date</th><th aria-label="Remove"></th><th>Total</th></tr></thead>
  <tbody><tr><td>SO-1</td><td>Acme</td><td>01 Mar 2026</td><td><button>x</button></td><td>1,000.00</td></tr>
    <tr><td colspan="5">No more.</td></tr></tbody>
  <tfoot><tr><td colspan="4">Total</td><td>1,000.00</td></tr></tfoot>
</table>`;

describe("naming each cell after its column", () => {
  it("names a body and a foot cell by the header over it, an unnamed header by its aria-label", () => {
    const root = pane(ORDERS);
    labelCells(root);
    const table = root.querySelector("table")!;
    expect(table.hasAttribute("data-cards")).toBe(true);
    expect(labels(table.tBodies[0]?.rows[0])).toEqual(["Number", "Customer", "Date", "Remove", "Total"]);
    // A cell across several columns is under none of them, and the cell after it is under its own.
    expect(labels(table.tBodies[0]?.rows[1])).toEqual([""]);
    expect(labels(table.tFoot!.rows[0])).toEqual(["", "Total"]);
  });

  it("leaves a table of three columns a table", () => {
    const root = pane("<table><thead><tr><th>Date</th><th>What</th><th>Amount</th></tr></thead>"
      + "<tbody><tr><td>1</td><td>2</td><td>3</td></tr></tbody></table>");
    labelCells(root);
    expect(root.querySelector("table")!.hasAttribute("data-cards")).toBe(false);
    expect(root.querySelector("td")!.hasAttribute("data-label")).toBe(false);
  });

  it("names a column under a header of two rows by its own cell, past a cell spanning both rows", () => {
    const root = pane(`<table><thead>
      <tr><th rowspan="2">Asset</th><th colspan="2">Opening</th><th colspan="2">Closing</th></tr>
      <tr><th>Cost</th><th>Written down</th><th>Cost</th><th>Written down</th></tr>
    </thead><tbody><tr><td>Lathe</td><td>1</td><td>2</td><td>3</td><td>4</td></tr></tbody></table>`);
    expect(columnNames(root.querySelector("table")!)).toEqual(["Asset", "Cost", "Written down", "Cost", "Written down"]);
  });

  it("names the rows a screen adds after it opened, and a header that changes", async () => {
    const root = pane(ORDERS);
    document.body.appendChild(root);
    const stop = keepCellsLabelled(root);
    const body = root.querySelector("tbody")!;
    body.insertAdjacentHTML("beforeend", "<tr><td>SO-2</td><td>Bose</td><td>02 Mar 2026</td><td></td><td>5.00</td></tr>");
    root.querySelectorAll("thead th")[1]!.textContent = "Buyer";
    await Promise.resolve();
    expect(labels(body.rows[2])).toEqual(["Number", "Buyer", "Date", "Remove", "Total"]);
    expect(labels(body.rows[0])[1]).toBe("Buyer");
    stop();
    root.remove();
  });
});
