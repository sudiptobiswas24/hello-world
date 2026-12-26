import { useState } from "react";
import { Link } from "react-router";

import { useAct, useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ActionButton } from "../../forms/Document";
import { DecimalInput, Field } from "../../forms/fields";
import { aboveZero } from "../../lib/decimal";
import { quantity } from "../../lib/format";

/** Where a routed line's goods are (goods-receipt-lines/{id}/route/), in the order line's unit. */
interface Route {
  destination: string;
  arrived_at: string;
  current_step: string;
  /** Where Move on takes them; null at the end of the route, or in inspection (accepted there, not moved on). */
  next_step: string | null;
  movable: string;
  steps: { warehouse: string; quantity: string }[];
  /** Each hop that stands, with the transfer it made: cancelling that transfer puts the goods back. */
  hops: { from: string; to: string; quantity: string; transfer: number; transfer_number: string }[];
}

const LINES = "/api/purchasing/goods-receipt-lines/";

/**
 * A line received through its warehouse's receipt route (an input bay, then inspection, then the shelf): where its
 * goods are now, Move on to the next step (advance/), and each hop's reverse, Put back, which cancels the transfer the
 * hop made. The route could be set on the Warehouse screen while only the API moved goods along it (w2-pur review).
 */
export function ReceiptRoute({ line }: { line: { id: number; description: string } }) {
  const { can } = useAccess();
  const act = useAct();
  const route = useGet<Route>(`${LINES}${line.id}/route/`);
  const [moving, setMoving] = useState("");
  const data = route.data;
  if (!data) return null;
  const mover = can("purchasing.change_goodsreceipt") && data.next_step !== null && aboveZero(data.movable);
  const putBack = can("inventory.change_stocktransfer");
  const title = `On its way in: ${line.description}`;

  const moveOn = () => void act.run("POST", `${LINES}${line.id}/advance/`, moving ? { quantity: moving } : {}, {
    done: (result) => {
      const moved = result as { from: string; to: string; quantity: string };
      return `${quantity(moved.quantity)} moved from ${moved.from} to ${moved.to}`;
    },
    onDone: () => setMoving(""),
  });
  const cancel = (hop: Route["hops"][number]) => void act.run(
    "POST", `/api/inventory/stock-transfers/${hop.transfer}/cancel/`,
    { memo: `Put back to ${hop.from}: moved on by mistake` },
    { done: `${quantity(hop.quantity)} put back in ${hop.from}` },
  );

  return (
    <section className="related" aria-label={title}>
      <h2 className="section-title">{title}</h2>
      <div className="lines">
      <table aria-label={`Steps of ${line.description}`}>
        <thead>
          <tr>
            <th scope="col">Step</th>
            <th scope="col" className="k-quantity">Here</th>
            <th scope="col" aria-label="Where they are now" />
          </tr>
        </thead>
        <tbody>
          {data.steps.map((step) => (
            <tr key={step.warehouse}>
              <td>{step.warehouse}{step.warehouse === data.destination ? " (its shelf)" : ""}</td>
              <td className="k-quantity">{quantity(step.quantity)}</td>
              <td>{step.warehouse === data.current_step && aboveZero(step.quantity) ? "Here now" : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      {data.next_step === null && data.current_step !== data.destination && (
        <p className="muted">In inspection: accept or reject it on the receipt; it does not simply move on.</p>
      )}
      {mover && (
        <div className="return-box">
          <Field label={`Quantity to move to ${data.next_step}`} hint={`Leave it empty for all ${quantity(data.movable)}`}>
            {(fid) => <DecimalInput id={fid} value={moving} onChange={setMoving} />}
          </Field>
          <ActionButton primary pending={act.pending} onClick={moveOn}>{`Move on to ${data.next_step}`}</ActionButton>
        </div>
      )}
      {data.hops.length > 0 && (
        <div className="lines">
        <table aria-label={`Moves of ${line.description}`}>
          <thead>
            <tr>
              <th scope="col">From</th>
              <th scope="col">To</th>
              <th scope="col" className="k-quantity">Quantity</th>
              <th scope="col">Transfer</th>
              <th scope="col" aria-label="Put back" />
            </tr>
          </thead>
          <tbody>
            {data.hops.map((hop) => (
              <tr key={hop.transfer}>
                <td>{hop.from}</td>
                <td>{hop.to}</td>
                <td className="k-quantity">{quantity(hop.quantity)}</td>
                <td>{can("inventory.view_stocktransfer")
                  ? <Link to={`/stores/transfers/${hop.transfer}`}>{hop.transfer_number}</Link> : hop.transfer_number}</td>
                <td>{putBack && (
                  <button type="button" className="btn" disabled={act.pending} onClick={() => cancel(hop)}>
                    {`Put back in ${hop.from}`}
                  </button>
                )}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </section>
  );
}
