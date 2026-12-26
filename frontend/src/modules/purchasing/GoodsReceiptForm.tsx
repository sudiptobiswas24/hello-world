import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useAct, useRecord, useReference } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { useAsk } from "../../forms/Ask";
import { ActionButton, DocHeader, Sheet } from "../../forms/Document";
import { CommitDecimal, CommitText, DecimalInput, Field } from "../../forms/fields";
import { aboveZero } from "../../lib/decimal";
import { date, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { RecordPanel } from "../../views/RecordScreen";

import { INSPECTION_PANELS } from "./inspection";
import { ReceiptRoute } from "./ReceiptRoute";
import { againstTheInvoice } from "./tolerance";
import { Trail } from "../../views/Trail";

interface ReceiptLine {
  id: number;
  order_line: number;
  description: string;
  warehouse: number;
  quantity_received: string;
  lot: number | null;
  lot_code: string;
  tracking: "none" | "lot" | "serial";
  /** Received through its warehouse's receipt route (an input bay, inspection) rather than straight to its shelf. */
  routed: boolean;
}

interface Receipt {
  id: number;
  number: string;
  purchase_order: number;
  order_number: string;
  vendor_name: string;
  receipt_date: string;
  reference: string;
  posted: boolean;
  reverses: number | null;
  lines: ReceiptLine[];
  weighing: number | null;
  weighing_number: string;
  documented_weight_kg: string | null;
  weight: WeightComparison | null;
  // The company's written objection to the goods (MSMED Act s.2(b)): made within 15 days of delivery, it moves the
  // day of acceptance, and a micro or small supplier's due date, to the day the supplier removes it.
  objected_on: string | null;
  objection: string;
  objection_removed_on: string | null;
}

/** The weighbridge's net beside the invoice weight and what was received, in the item's stocking unit. */
interface WeightComparison {
  weighing: string; typed: boolean; unit: string; net: string; documented: string | null; received: string;
  shortage: string | null; allowance: string; tolerance_percent: string; beyond_tolerance: boolean;
  // One truck, several orders (O733): the truck's whole net, and the other receipts it brought.
  truck_net_kg: string; net_kg: string; shared_with: string[];
}

interface WeighingRow { id: number; number: string; vehicle_number: string; state: string; net_kg: string | null }

interface Warehouse {
  id: number;
  code: string;
}

const ENDPOINT = "/api/purchasing/goods-receipts/";
const LINES = "/api/purchasing/goods-receipt-lines/";

/**
 * What came through the gate: the mirror of a delivery. A draft's
 * quantities are cut to what was actually unloaded and each tracked
 * line is given the batch on its bags, because the receipt is where a
 * batch enters the company; posting puts it on the shelf. A mistake is
 * sent back, all or part, never edited.
 */
export default function GoodsReceiptForm() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { can } = useAccess();
  const record = useRecord<Receipt>(ENDPOINT, id);
  const warehouses = useReference<Warehouse>("/api/inventory/warehouses/");
  const weighings = useReference<WeighingRow>("/api/inventory/weighings/", undefined, can("inventory.view_weighing"));
  const act = useAct<Receipt>();
  const [returning, setReturning] = useState<Record<number, string> | null>(null);
  const [debit, setDebit] = useState(true);
  const { ask, dialog } = useAsk();

  if (record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  const receipt = record.data;
  if (!receipt) return <div className="loading">Opening…</div>;

  const editable = !receipt.posted && can("purchasing.change_goodsreceiptline");
  const where = (wid: number) => warehouses.data?.find((w) => w.id === wid)?.code ?? `#${wid}`;
  const unnamed = receipt.lines.filter((line) => line.tracking !== "none" && !line.lot);
  const state = receipt.reverses ? "Sent back" : receipt.posted ? "Received" : "Draft";

  const object = async () => {
    const said = await ask({ title: "Object to the goods", submit: "Record the objection",
      note: "Made in writing within 15 days of delivery, it moves the day the goods count as accepted to the day the supplier removes it.",
      fields: [{ key: "objected_on", label: "Objected on", kind: "date" },
        { key: "objection", label: "What it said", hint: "As in the letter; its number is filed with it" }] });
    if (said === null) return;
    void act.run("POST", `${ENDPOINT}${receipt.id}/objection/`, said, { done: "Objection recorded" });
  };
  const removed = async () => {
    const said = await ask({ title: "The objection removed", submit: "Record it removed",
      note: "The day the supplier put it right: the goods count as accepted on it.",
      fields: [{ key: "objection_removed_on", label: "Removed on", kind: "date" }] });
    if (said === null) return;
    void act.run("POST", `${ENDPOINT}${receipt.id}/objection/`, said, { done: "Objection removed" });
  };
  const withdraw = () => {
    if (!window.confirm("Withdraw the objection? Use this only for one keyed in error: the goods then count as accepted on delivery.")) return;
    void act.run("DELETE", `${ENDPOINT}${receipt.id}/objection/`, undefined, { done: "Objection withdrawn" });
  };
  const objects = receipt.posted && !receipt.reverses && can("purchasing.object_goodsreceipt");

  const post = () => act.run("POST", `${ENDPOINT}${receipt.id}/post_receipt/`, {}, {
    done: (result) => `${(result as Receipt).number} received`,
  });
  const sendBack = async () => {
    const quantities = Object.fromEntries(Object.entries(returning ?? {}).filter(([, q]) => aboveZero(q)));
    if (Object.keys(quantities).length === 0) return;
    const outcome = await act.run("POST", `${ENDPOINT}${receipt.id}/return_receipt/`, {
      quantities, debit_bills: debit,
    }, { done: debit ? "Sent back, and the bill debited" : "Sent back" });
    if (outcome.ok) {
      setReturning(null);
      navigate(`/purchasing/goods-in/${outcome.data.id}`);
    }
  };

  return (
    <article className="doc">
      <DocHeader back="/purchasing/goods-in" backLabel="Goods in" title="Goods receipt" number={receipt.number || "Draft receipt"}
        state={state} tone={receipt.reverses ? "info" : receipt.posted ? "done" : "draft"}>
        {!receipt.posted && can("purchasing.post_goodsreceipt") && (
          <ActionButton primary pending={act.pending} disabled={receipt.lines.length === 0} onClick={() => void post()}>Post receipt</ActionButton>
        )}
        {receipt.posted && !receipt.reverses && can("purchasing.post_goodsreceipt") && returning === null && (
          <ActionButton pending={act.pending} onClick={() => setReturning({})}>Send goods back</ActionButton>
        )}
        {objects && !receipt.objected_on && (
          <ActionButton pending={act.pending} onClick={() => void object()}>Object to the goods</ActionButton>
        )}
        {objects && receipt.objected_on && !receipt.objection_removed_on && (
          <ActionButton pending={act.pending} onClick={() => void removed()}>Objection removed</ActionButton>
        )}
        {objects && receipt.objected_on && (
          <ActionButton pending={act.pending} onClick={withdraw}>Withdraw the objection</ActionButton>
        )}
        <a className="btn" href={`${ENDPOINT}${receipt.id}/pdf/`} target="_blank" rel="noopener">PDF</a>
      </DocHeader>
      {dialog}

      {!receipt.posted && unnamed.length > 0 && (
        <div className="note warn" role="note">
          <strong>Name the batch of {unnamed.map((line) => line.description).join(", ")} before posting.</strong>
          <span> It is written on the bags; this is where it enters the company.</span>
        </div>
      )}

      <Sheet>
        <div className="field-grid">
          <Field label="Vendor">{(fid) => <output id={fid}>{receipt.vendor_name}</output>}</Field>
          <Field label="Order">{(fid) => <output id={fid}><Link to={`/purchasing/orders/${receipt.purchase_order}`}>{receipt.order_number || "Open the order"}</Link></output>}</Field>
          <Field label="Date">{(fid) => <output id={fid}>{date(receipt.receipt_date)}</output>}</Field>
          {/* The supplier's challan or delivery note number, typed while the receipt is a draft (O398). */}
          <Field label="Reference" hint="The supplier's challan or delivery note number">{(fid) => (!receipt.posted
            && can("purchasing.change_goodsreceipt")) ? (
              <CommitText value={receipt.reference ?? ""} label="Reference" placeholder="Challan number"
                onCommit={(value) => void act.run("PATCH", `${ENDPOINT}${receipt.id}/`, { reference: value })} />
            ) : <output id={fid}>{receipt.reference || "—"}</output>}</Field>
          <Field label="Weighbridge slip">{(fid) => (!receipt.posted && can("purchasing.change_goodsreceipt")
            && can("inventory.view_weighing")) ? (
              <select id={fid} value={receipt.weighing ?? ""}
                onChange={(event) => void act.run("PATCH", `${ENDPOINT}${receipt.id}/`,
                  { weighing: event.target.value ? Number(event.target.value) : null })}>
                <option value="">Not weighed</option>
                {(weighings.data ?? []).filter((row) => row.state === "weighed" || row.id === receipt.weighing).map((row) => (
                  <option key={row.id} value={row.id}>{row.number} · {row.vehicle_number} · {row.net_kg} kg net</option>
                ))}
              </select>
            ) : <output id={fid}>{receipt.weighing_number || "—"}</output>}</Field>
          <Field label="Invoice weight (kg)">{(fid) => (!receipt.posted && can("purchasing.change_goodsreceipt")) ? (
            <CommitDecimal value={receipt.documented_weight_kg ?? ""} places={3} label="Invoice weight (kg)"
              onCommit={(value) => void act.run("PATCH", `${ENDPOINT}${receipt.id}/`, { documented_weight_kg: value || null })} />
          ) : <output id={fid}>{receipt.documented_weight_kg ? quantity(receipt.documented_weight_kg) : "—"}</output>}</Field>
          {receipt.weight && (
            <Field label="Weighed">{(fid) => (
              <output id={fid} className="weight-comparison">
                {quantity(receipt.weight!.net)} {receipt.weight!.unit} net{receipt.weight!.typed ? " (typed)" : ""}
                {receipt.weight!.shared_with.length > 0 && <> (its share of the truck's {quantity(receipt.weight!.truck_net_kg)} kg,
                  split with {receipt.weight!.shared_with.join(", ")} by invoice weight)</>}
                {receipt.weight!.documented && <>; invoice {quantity(receipt.weight!.documented)}</>}
                ; received {quantity(receipt.weight!.received)}
                {receipt.weight!.shortage && <>; {againstTheInvoice(receipt.weight!.shortage, receipt.weight!.beyond_tolerance)}</>}
              </output>
            )}</Field>
          )}
          {receipt.objected_on && (
            <Field label="Objection">{(fid) => (
              <output id={fid}>
                Made {date(receipt.objected_on)}: {receipt.objection}
                {receipt.objection_removed_on ? `; removed ${date(receipt.objection_removed_on)}` : "; not yet removed"}
              </output>
            )}</Field>
          )}
          {receipt.reverses && <Field label="Sends back">{(fid) => <output id={fid}><Link to={`/purchasing/goods-in/${receipt.reverses}`}>The original receipt</Link></output>}</Field>}
        </div>

        <div className="lines">
          <table>
            <thead>
              <tr>
                <th scope="col">Goods</th>
                <th scope="col">To</th>
                <th scope="col">Batch</th>
                <th scope="col" className="k-quantity">Quantity</th>
                {returning !== null && <th scope="col" className="k-quantity">Going back</th>}
              </tr>
            </thead>
            <tbody>
              {receipt.lines.map((line) => (
                <tr key={line.id}>
                  <td>{line.description}</td>
                  <td>{where(line.warehouse)}</td>
                  <td>
                    {line.tracking === "none" ? <span className="muted">—</span>
                      : editable ? (
                        <CommitText value={line.lot_code} label={`Batch of ${line.description}`} placeholder="As on the bags"
                          onCommit={(batch) => void act.run("PATCH", `${LINES}${line.id}/`, { batch })} />
                      ) : line.lot_code || "—"}
                  </td>
                  <td className="k-quantity">
                    {editable ? (
                      <CommitDecimal value={line.quantity_received} label={`Quantity of ${line.description}`}
                        onCommit={(q) => void act.run("PATCH", `${LINES}${line.id}/`, { quantity_received: q })} />
                    ) : quantity(line.quantity_received)}
                  </td>
                  {returning !== null && (
                    <td className="k-quantity">
                      <DecimalInput className="cell-input" aria-label={`Quantity of ${line.description} going back`}
                        value={returning[line.id] ?? ""} onChange={(q) => setReturning({ ...returning, [line.id]: q })} />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {returning !== null && (
          <div className="return-box">
            <label className="check">
              <input type="checkbox" checked={debit} onChange={(e) => setDebit(e.target.checked)} />
              Debit the vendor's bill for what goes back (clear this when a replacement is coming)
            </label>
            <ActionButton primary pending={act.pending} onClick={() => void sendBack()}>Post the return</ActionButton>
            <button type="button" className="btn" onClick={() => setReturning(null)}>Not now</button>
          </div>
        )}
      </Sheet>
      {receipt.posted && !receipt.reverses && receipt.lines.filter((line) => line.routed).map((line) => (
        <ReceiptRoute key={line.id} line={line} />
      ))}
      {receipt.posted && INSPECTION_PANELS.map((panel) => (
        <RecordPanel key={panel.title} panel={panel} record={receipt as unknown as Record<string, unknown> & { id: number }} />
      ))}
      {receipt && <Trail model="purchasing.goodsreceipt" id={receipt.id} />}
    </article>
  );
}
