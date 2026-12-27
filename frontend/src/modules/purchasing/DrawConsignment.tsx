import { useState } from "react";
import { useNavigate } from "react-router";

import { useAct, useGet, useReference } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ActionButton } from "../../forms/Document";
import { DecimalInput, Field, today } from "../../forms/fields";
import { usableWarehouse } from "../../forms/WarehouseChoice";
import { aboveZero } from "../../lib/decimal";
import { quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { DataTable, type Column } from "../../views/DataTable";

interface Held {
  id: string; item: string; item_id: number; warehouse: string; warehouse_id: number; vendor: string;
  vendor_id: number; quantity: string; [key: string]: unknown;
}
interface Warehouse { id: number; code: string; name: string; [key: string]: unknown }
interface Drawn { order: string; order_id: number; bill: string; bill_id: number }
interface Draw {
  id: string; order: string; order_id: number; drawn_on: string; vendor: string; item: string; bay: string;
  drawn: string; held: string; [key: string]: unknown;
}
interface PutBack { return: string; return_id: number; debit_notes: { id: number; number: string; total: string }[] }

const ENDPOINT = "/api/purchasing/purchasing-reports/";

/**
 * A vendor's stock standing on our floor, and drawing some of it into ownership: the moment it is bought. One press
 * makes the confirmed order, receives it into our own warehouse at the agreed price (or the price given), takes it off
 * the consignment shelf and posts the bill, so the stock and what is owed for it land together.
 *
 * Its reverse (O828): a draw made in error is put back. The goods go back on consignment in the vendor's bay they
 * still stand in, by a return of the draw's receipt whose debit note takes the bill back for them.
 */
export default function DrawConsignment() {
  const { can } = useAccess();
  const navigate = useNavigate();
  const held = useGet<Held[]>(`${ENDPOINT}consignment/`);
  const warehouses = useReference<Warehouse>("/api/inventory/warehouses/");
  const act = useAct<Drawn>();
  const draws = useGet<Draw[]>(`${ENDPOINT}consignment-draws/`, undefined, can("purchasing.post_bill"));
  const back = useAct<PutBack>();
  const [puttingBack, setPuttingBack] = useState<Draw | null>(null);
  const [backForm, setBackForm] = useState({ quantity: "", on_date: today() });
  const [drawing, setDrawing] = useState<Held | null>(null);
  const [form, setForm] = useState({ quantity: "", to_warehouse: "", unit_price: "", on_date: today() });
  const own = ((warehouses.data ?? []) as unknown as Record<string, unknown>[]).filter(usableWarehouse) as unknown as Warehouse[];
  const mayDraw = can("purchasing.post_bill");

  const columns: Column<Held>[] = [
    { key: "vendor", label: "Vendor" },
    { key: "item", label: "Item" },
    { key: "warehouse", label: "On consignment at", width: "12rem" },
    { key: "quantity", label: "On hand", kind: "quantity", width: "8rem" },
    ...(mayDraw ? [{ key: "draw", label: "", width: "7rem", render: (row: Held) => (
      <button type="button" className="btn" aria-label={`Draw ${row.item} from ${row.warehouse}`}
        onClick={() => { setDrawing(row); setForm({ quantity: "", to_warehouse: "", unit_price: "", on_date: today() }); }}>
        Draw
      </button>
    ) }] : []),
  ];

  const drawColumns: Column<Draw>[] = [
    { key: "order", label: "Drawn on", width: "9rem" },
    { key: "drawn_on", label: "Date", kind: "date", width: "8rem" },
    { key: "item", label: "Item" },
    { key: "bay", label: "From", width: "12rem" },
    { key: "drawn", label: "Drawn", kind: "quantity", width: "7rem" },
    { key: "held", label: "Still ours", kind: "quantity", width: "7rem" },
    { key: "back", label: "", width: "8rem", render: (row: Draw) => (
      <button type="button" className="btn" aria-label={`Put back ${row.item} drawn on ${row.order}`}
        onClick={() => { setPuttingBack(row); setBackForm({ quantity: "", on_date: today() }); }}>
        Put back
      </button>
    ) },
  ];

  const putBack = async () => {
    if (!puttingBack) return;
    const outcome = await back.run("POST", `${ENDPOINT}put-back-on-consignment/`, {
      order: puttingBack.order_id, on_date: backForm.on_date,
      ...(backForm.quantity ? { quantity: backForm.quantity } : {}),
    }, { done: (made) => `Put back on ${made.return}${made.debit_notes.length ? `, debit note ${made.debit_notes.map((note) => note.number).join(", ")} posted` : ""}` });
    if (outcome.ok) {
      setPuttingBack(null);
      void draws.refetch();
      void held.refetch();
    }
  };

  const draw = async () => {
    if (!drawing) return;
    const outcome = await act.run("POST", `${ENDPOINT}draw-consignment/`, {
      item: drawing.item_id, from_warehouse: drawing.warehouse_id, quantity: form.quantity,
      to_warehouse: form.to_warehouse ? Number(form.to_warehouse) : null, on_date: form.on_date,
      ...(form.unit_price ? { unit_price: form.unit_price } : {}),
    }, { done: (made) => `Drawn on ${made.order}, and bill ${made.bill} posted` });
    if (outcome.ok) navigate(`/purchasing/bills/${outcome.data.bill_id}`);
  };

  return (
    <section className="report">
      <header className="list-head"><h1>Draw consignment stock</h1></header>
      {held.isError ? <ErrorPanel error={held.error} retry={() => void held.refetch()} /> : (
        <DataTable<Held> caption="The vendors' stock on our floor"
          rows={(held.data ?? []).map((row) => ({ ...row, id: `${row.warehouse_id}-${row.item_id}` }))}
          columns={columns} pending={held.isPending} empty="No vendor's stock is on our floor." />
      )}
      {mayDraw && (draws.isError ? <ErrorPanel error={draws.error} retry={() => void draws.refetch()} /> : (
        <DataTable<Draw> caption="Drawn, and still ours to put back"
          rows={(draws.data ?? []).map((row) => ({ ...row, id: String(row.order_id) }))}
          columns={drawColumns} pending={draws.isPending} empty="Nothing drawn is still held." />
      ))}
      {puttingBack && (
        <form className="sheet action-form" aria-label={`Put back ${puttingBack.item}`}
          onSubmit={(event) => { event.preventDefault(); void putBack(); }}>
          <h2>Put back {puttingBack.item} drawn on {puttingBack.order}</h2>
          <p className="muted">{quantity(puttingBack.held)} still ours. They go back on consignment in {puttingBack.bay},
            and the bill is debited for them at once.</p>
          <div className="field-grid">
            <Field label="Quantity to put back" hint="Left empty, all still ours">{(id) => (
              <DecimalInput id={id} value={backForm.quantity} onChange={(value) => setBackForm({ ...backForm, quantity: value })} />
            )}</Field>
            <Field label="On">{(id) => (
              <input id={id} type="date" value={backForm.on_date} onChange={(event) => setBackForm({ ...backForm, on_date: event.target.value })} />
            )}</Field>
          </div>
          <div className="row-actions">
            <ActionButton primary pending={back.pending} onClick={() => void putBack()}>Put back and debit the bill</ActionButton>
            <button type="button" className="btn" onClick={() => setPuttingBack(null)}>Not now</button>
          </div>
        </form>
      )}
      {drawing && (
        <form className="sheet action-form" aria-label={`Draw ${drawing.item}`}
          onSubmit={(event) => { event.preventDefault(); void draw(); }}>
          <h2>Draw {drawing.item} from {drawing.warehouse}</h2>
          <p className="muted">{quantity(drawing.quantity)} on hand, {drawing.vendor}'s until drawn. The bill is posted at once.</p>
          <div className="field-grid">
            <Field label="Quantity">{(id) => (
              <DecimalInput id={id} value={form.quantity} onChange={(value) => setForm({ ...form, quantity: value })} />
            )}</Field>
            <Field label="Into">{(id) => (
              <select id={id} value={form.to_warehouse} onChange={(event) => setForm({ ...form, to_warehouse: event.target.value })}>
                <option value="">Choose our warehouse</option>
                {own.filter((w) => w.id !== drawing.warehouse_id).map((w) => <option key={w.id} value={w.id}>{w.name || w.code}</option>)}
              </select>
            )}</Field>
            <Field label="Price each" hint="Left empty, the agreed price on the day">{(id) => (
              <DecimalInput id={id} value={form.unit_price} onChange={(value) => setForm({ ...form, unit_price: value })} />
            )}</Field>
            <Field label="On">{(id) => (
              <input id={id} type="date" value={form.on_date} onChange={(event) => setForm({ ...form, on_date: event.target.value })} />
            )}</Field>
          </div>
          <div className="row-actions">
            <ActionButton primary pending={act.pending} disabled={!aboveZero(form.quantity) || !form.to_warehouse}
              onClick={() => void draw()}>Draw and post the bill</ActionButton>
            <button type="button" className="btn" onClick={() => setDrawing(null)}>Not now</button>
          </div>
        </form>
      )}
    </section>
  );
}
