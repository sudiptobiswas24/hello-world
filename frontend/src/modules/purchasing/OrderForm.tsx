import { useNavigate, useParams } from "react-router";
import { Trail } from "../../views/Trail";

import { useAct, useGet, useRecord } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ExtraFields } from "../../forms/ExtraFields";
import { FieldSection } from "../../forms/FieldSection";
import { ActionButton, DocHeader, Sheet, Steps, Totals } from "../../forms/Document";
import { Field, today } from "../../forms/fields";
import { Lines, NewLines, lineBody, type NewLine, type TradeLine } from "../../forms/Lines";
import { PartyPicker } from "../../forms/PartyPicker";
import { RecordPicker } from "../../forms/RecordPicker";
import { RelatedList } from "../../forms/Related";
import { useDraft } from "../../forms/useDraft";
import { owesWithoutAWarehouse, WarehouseChoice } from "../../forms/WarehouseChoice";
import { date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { useRefs } from "../../views/RecordScreen";
import { orderTermFields } from "../parties/tradeTerms";
import { SmartButtons } from "../../views/SmartButtons";
import { purchaseOrderButtons } from "./smart";
import { LineTolerances } from "./tolerance";

interface PurchaseOrder {
  // Why the order refuses Cancel, or "" (O681): the record's own refusal, so no Cancel is offered to fail.
  not_cancellable?: string;
  id: number;
  number: string;
  vendor: number | null;
  vendor_name: string;
  // Who chases it with the vendor (the pending-lines report lists it under them): reassigned at any time.
  buyer: number | null;
  buyer_name: string;
  order_date: string;
  reference: string;
  old_number?: string;
  status: "draft" | "confirmed" | "cancelled";
  lines: (TradeLine & { quantity_received: string; quantity_billed: string; quantity_open: string; warehouse: number | null })[];
  subtotal: string;
  tax_total: string;
  total: string;
  /** The currency its amounts are in when it is not the base; null for the base (O611). */
  foreign_currency?: string | null;
  receipt_status: string;
  bill_status: string;
  [key: string]: unknown;
}

interface Approval {
  status: string;
  reasons: string[];
}

const TERM_FIELDS = orderTermFields("buy");
const ENDPOINT = "/api/purchasing/purchase-orders/";

function stage(order: PurchaseOrder): number {
  if (order.status === "draft") return 0;
  if (order.bill_status === "full") return 3;
  if (order.receipt_status === "full") return 2;
  return 1;
}

/**
 * A purchase order from its draft to fully billed: the mirror of the
 * sales order. Where the policy asks for a signature, the order says
 * why, and only someone who may approve sees Approve; who may sign for
 * how much is the server's to decide.
 */
export default function OrderForm() {
  const { id } = useParams();
  const isNew = id === "new";
  const navigate = useNavigate();
  const { can } = useAccess();
  const record = useRecord<PurchaseOrder>(ENDPOINT, id);
  const order = record.data;
  const draft = useDraft<PurchaseOrder>(isNew ? ({ vendor: null, order_date: today(), reference: "" } as unknown as PurchaseOrder) : order);
  const act = useAct<PurchaseOrder>();
  const approval = useGet<Approval>(`${ENDPOINT}${order?.id}/approval/`, undefined, order?.status === "draft");

  const refs = useRefs(TERM_FIELDS);
  if (!isNew && record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  if (!isNew && !order) return <div className="loading">Opening…</div>;

  const editable = isNew || (order?.status === "draft" && can("purchasing.change_purchaseorder"));
  // Who chases the order is not a term of it: changed on a confirmed order as well.
  const buyerEditable = editable || (order?.status === "confirmed" && can("purchasing.change_purchaseorder"));
  const value = draft.value;
  const newLines = ((value as Record<string, unknown>).new_lines as NewLine[] | undefined) ?? [];
  const waiting = approval.data?.status === "pending";

  const save = async () => {
    if (isNew) {
      const outcome = await act.run("POST", ENDPOINT, {
        vendor: value.vendor, order_date: value.order_date, reference: value.reference,
        ...(value.buyer ? { buyer: value.buyer } : {}),
        new_lines: newLines.map(lineBody),
      }, { done: "Order created" });
      if (outcome.ok) {
        draft.reset();
        navigate(`/purchasing/orders/${outcome.data.id}`, { replace: true });
      } else draft.failed(outcome.error);
      return;
    }
    const outcome = await act.run("PATCH", `${ENDPOINT}${order!.id}/`, draft.changes, { done: "Saved" });
    if (outcome.ok) draft.reset();
    else draft.failed(outcome.error);
  };

  const run = (action: string, done: string, then?: (result: unknown) => void, body?: unknown) =>
    act.run("POST", `${ENDPOINT}${order!.id}/${action}/`, body ?? {}, { done, onDone: then as never });

  return (
    <article className="doc">
      <DocHeader back="/purchasing/orders" backLabel="Purchase orders" title="New purchase order" number={order?.number}
        state={order ? order.status : undefined}
        tone={order?.status === "confirmed" ? "confirmed" : order?.status === "cancelled" ? "cancelled" : "draft"}>
        {buyerEditable && (draft.dirty || isNew) && (
          <ActionButton primary pending={act.pending} onClick={() => void save()}>{isNew ? "Create" : "Save"}</ActionButton>
        )}
        {order?.status === "draft" && waiting && can("purchasing.approve_purchaseorder") && (
          <ActionButton pending={act.pending} onClick={() => void run("approve", "Approved")}>Approve</ActionButton>
        )}
        {order?.status === "draft" && !draft.dirty && can("purchasing.change_purchaseorder") && (
          <ActionButton primary pending={act.pending} disabled={order.lines.length === 0} onClick={() => void run("confirm", `${order.number || "Order"} confirmed`)}>
            Confirm
          </ActionButton>
        )}
        {order?.status === "confirmed" && order.receipt_status !== "full" && can("purchasing.add_goodsreceipt") && (
          <WarehouseChoice label="Receive" prompt="Arrives at" confirm="Draft receipt" pending={act.pending}
            receivingFrom={order.vendor}
            needsOne={owesWithoutAWarehouse(order.lines)}
            go={(warehouse) => void run("receive", "Receipt drafted", (r) => navigate(`/purchasing/goods-in/${(r as { id: number }).id}`),
              warehouse ? { warehouse } : {})} />
        )}
        {order?.status === "confirmed" && order.bill_status !== "full" && can("purchasing.add_bill") && (
          <ActionButton pending={act.pending} onClick={() => void run("create_bill", "Bill drafted", (bill) => navigate(`/purchasing/bills/${(bill as { id: number }).id}`))}>
            Bill
          </ActionButton>
        )}
        {order && order.status !== "cancelled" && !order.not_cancellable && can("purchasing.change_purchaseorder") && (
          <ActionButton danger pending={act.pending} onClick={() => {
            if (window.confirm(`Cancel ${order.number || "this order"}? It cannot be undone.`)) void run("cancel", "Order cancelled");
          }}>
            Cancel order
          </ActionButton>
        )}
        {order && <a className="btn" href={`${ENDPOINT}${order.id}/pdf/`} target="_blank" rel="noopener">PDF</a>}
        {order && order.status === "confirmed" && can("purchasing.change_purchaseorder") && (
          <ActionButton pending={act.pending} onClick={() => void run("send", "Sent to the vendor")}>Email</ActionButton>
        )}
      </DocHeader>
      {order && <SmartButtons buttons={purchaseOrderButtons(order.id)} />}

      {order && order.status !== "cancelled" && <Steps steps={["Draft", "Confirmed", "Received", "Billed"]} at={stage(order)} />}
      {order?.status === "draft" && waiting && (approval.data?.reasons.length ?? 0) > 0 && (
        <div className="note warn" role="note">
          <strong>Needs approval before it can be confirmed.</strong>
          <ul>{approval.data!.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
        </div>
      )}

      <Sheet>
        <div className="field-grid">
          <Field label="Vendor" errors={draft.errors.vendor}>
            {(fid) => editable
              ? <PartyPicker role="vendor" id={fid} value={(value.vendor as number | null) ?? null} invalid={!!draft.errors.vendor} onChange={(v) => draft.set("vendor", v as never)} />
              : <output id={fid}>{order?.vendor_name}</output>}
          </Field>
          <Field label="Order date" errors={draft.errors.order_date}>
            {(fid) => editable
              ? <input id={fid} type="date" value={String(value.order_date ?? "")} onChange={(e) => draft.set("order_date", e.target.value as never)} />
              : <output id={fid}>{date(order?.order_date)}</output>}
          </Field>
          <Field label="Reference" errors={draft.errors.reference}>
            {(fid) => editable
              ? <input id={fid} value={String(value.reference ?? "")} onChange={(e) => draft.set("reference", e.target.value as never)} placeholder="Their quotation number" />
              : <output id={fid}>{order?.reference || "—"}</output>}
          </Field>
          <Field label="Buyer" errors={draft.errors.buyer}>
            {(fid) => buyerEditable
              ? <RecordPicker<{ id: number; name: string; code: string }> id={fid} endpoint="/api/core/parties/"
                  fixed={{ role_assignments__role: "employee", is_active: "true" }}
                  value={(value.buyer as number | null) ?? null} invalid={!!draft.errors.buyer}
                  onChange={(v) => draft.set("buyer", v as never)} label={(row) => row.name} detail={(row) => row.code}
                  placeholder={isNew ? "You, if left blank" : "Type an employee's name or code"} />
              : <output id={fid}>{order?.buyer_name || "—"}</output>}
          </Field>
          {/* Brought in with the order book at go-live (O713): the number its people knew it by. */}
          {order?.old_number && (
            <Field label="Old system's number">
              {(fid) => <output id={fid}>{order.old_number}</output>}
            </Field>
          )}
        </div>
        {/* The order's own, taken from the party's terms when it was made: a new order has them once it is saved. */}
        {!isNew && <FieldSection title="Terms" fields={TERM_FIELDS} value={value} set={(key, next) => draft.set(key, next as never)}
          errors={draft.errors} editable={editable} refs={refs} />}
        <ExtraFields kind="purchasing.purchaseorder" value={value.extra as Record<string, unknown> | undefined} set={(next) => draft.set("extra", next as never)} errors={draft.errors} editable={editable} />
        {draft.errors.non_field_errors && <p className="form-error" role="alert">{draft.errors.non_field_errors.join(" ")}</p>}

        {order && (
          <>
            <Lines lines={order.lines} endpoint="/api/purchasing/purchase-order-lines/" parent="order" parentId={order.id} receiving charges
              withUom side="purchase" editable={order.status === "draft" && can("purchasing.change_purchaseorder")}
              closable={order.status === "confirmed" && can("purchasing.change_purchaseorder")}
              extra={[
                ...(order.lines.some((line) => line.contract_index_value) ? [
                  { label: "Circular", render: (line: TradeLine) => (line.contract_index_value ? quantity(line.contract_index_value as string) : "") }] : []),
                ...(order.status === "confirmed" ? [
                { label: "Received", render: (line: TradeLine) => quantity(line.quantity_received as string) },
                { label: "Billed", render: (line: TradeLine) => quantity(line.quantity_billed as string) },
              ] : [])]} />
            <Totals rows={[["Untaxed", order.subtotal], ["Tax", order.tax_total], ["Total", order.total, true]]} currency={order.foreign_currency} />
            <LineTolerances lines={order.lines as never}
              editable={order.status === "draft" && can("purchasing.change_purchaseorderline")} />
          </>
        )}
        {isNew && (
          <>
            <NewLines lines={newLines} onChange={(next) => draft.set("new_lines" as never, next as never)} errors={draft.errors} side="purchase" receiving withUom charges />
            <p className="muted">Add its lines, then create it: the order and its lines are saved together. Prices come from the vendor's price list where one is agreed.</p>
          </>
        )}
      </Sheet>

      {order && order.status === "confirmed" && (
        <div className="related">
          <RelatedList title="Goods in" endpoint="/api/purchasing/goods-receipts/" permission="purchasing.view_goodsreceipt"
            query={{ purchase_order: order.id }} href={(row) => `/purchasing/goods-in/${row.id}`}
            cells={(row) => [String(row.number || "Draft"), date(String(row.receipt_date)), row.reverses ? "Sent back" : row.posted ? "Received" : "Draft"]} />
          <RelatedList title="Bills" endpoint="/api/purchasing/bills/" permission="purchasing.view_bill"
            query={{ purchase_order: order.id }} href={(row) => `/purchasing/bills/${row.id}`}
            cells={(row) => [String(row.number || "Draft"), date(String(row.bill_date)), money(String(row.total))]} />
        </div>
      )}
      {order && <Trail model="purchasing.purchaseorder" id={order.id} />}
    </article>
  );
}
