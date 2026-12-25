import { useAct } from "../../api/hooks";
import { CommitDecimal } from "../../forms/fields";
import { isNegative, quantity } from "../../lib/format";

interface ToleranceLine {
  id: number; item: number | null; label?: string; description?: string; quantity: string;
  receiving_tolerance_percent: string | null; most_receivable: string | null; quantity_received?: string;
  [key: string]: unknown;
}

/**
 * Each item line's receiving tolerance, a per cent either way (O733): taken from the item, or the vendor's for it,
 * as the line was saved, and typed over here while the order is a draft. "Up to" is the most a receipt may bring
 * in on the line; short of the quantity by no more than the tolerance, the line is met.
 */
export function LineTolerances({ lines, editable }: { lines: ToleranceLine[]; editable: boolean }) {
  const act = useAct();
  const items = lines.filter((line) => line.item);
  if (!items.length) return null;
  return (
    <section className="related-list" aria-label="Receiving tolerance">
      <h2>Receiving tolerance</h2>
      <table>
        <thead>
          <tr><th scope="col">Line</th><th scope="col" className="k-quantity">Ordered</th>
            <th scope="col" className="k-quantity">Either way</th><th scope="col" className="k-quantity">Up to</th></tr>
        </thead>
        <tbody>
          {items.map((line, index) => (
            <tr key={line.id}>
              <td>{String(line.label || line.description || `Line ${index + 1}`)}</td>
              <td className="k-quantity">{quantity(line.quantity)}</td>
              <td className="k-quantity">
                {editable ? (
                  <CommitDecimal value={line.receiving_tolerance_percent ?? ""} places={2}
                    label={`Line ${index + 1} tolerance`}
                    onCommit={(value) => void act.run("PATCH", `/api/purchasing/purchase-order-lines/${line.id}/`,
                      { receiving_tolerance_percent: value || null }, { done: "Tolerance saved" })} />
                ) : `${line.receiving_tolerance_percent ?? "0"}%`}
              </td>
              <td className="k-quantity">{line.most_receivable ? quantity(line.most_receivable) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/**
 * The weighbridge against the invoice, in words. A truck lighter than its invoice is short, within the tolerance or
 * beyond it (a claim); a heavier one is over it. Once one weighing could carry several orders and a share come in
 * over its invoice within tolerance, the heavier truck read "short -18" (seen driving the demo plant).
 */
export function againstTheInvoice(shortage: string, beyond: boolean): string {
  if (quantity(shortage).replace("-", "") === "0") return "as invoiced";
  if (isNegative(shortage)) return `over the invoice by ${quantity(shortage.replace("-", ""))}`;
  return `short ${quantity(shortage)}${beyond ? ", beyond the tolerance: a claim" : ", within the tolerance"}`;
}
