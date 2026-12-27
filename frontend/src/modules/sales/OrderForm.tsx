import { useNavigate, useParams } from "react-router";

import { useAct, useGet, useRecord } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ExtraFields } from "../../forms/ExtraFields";
import { FieldSection } from "../../forms/FieldSection";
import { ActionButton, DocHeader, Sheet, Steps, Totals } from "../../forms/Document";
import { Field, today } from "../../forms/fields";
import { Lines, NewLines, lineBody, type NewLine, type TradeLine } from "../../forms/Lines";
import { PartyPicker } from "../../forms/PartyPicker";
import { RecordPicker } from "../../forms/RecordPicker";
import { useDraft } from "../../forms/useDraft";
import { owesWithoutAWarehouse, WarehouseChoice } from "../../forms/WarehouseChoice";
import { date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { useRefs } from "../../views/RecordScreen";
import { orderTermFields } from "../parties/tradeTerms";
import { ORDER_BROKER_FIELDS, orderBrokerFields } from "./brokerRefs";
import { RelatedList } from "../../forms/Related";
import { Trail } from "../../views/Trail";
import { SmartButtons } from "../../views/SmartButtons";
import { orderButtons } from "./smart";

export interface Order {
  // Why the order refuses Cancel, or "" (O681): the record's own refusal, so no Cancel is offered to fail.
  not_cancellable?: string;
  sample?: string;
  id: number;
  number: string;
  customer: number | null;
  customer_name: string;
  order_date: string;
  reference: string;
  customer_po_date?: string | null;
  old_number?: string;
  status: "draft" | "confirmed" | "cancelled";
  lines: (TradeLine & { quantity_shipped: string; quantity_invoiced: string; quantity_open: string })[];
  subtotal: string;
  tax_total: string;
  total: string;
  /** The currency its amounts are in when it is not the base; null for the base (O611). */
  foreign_currency?: string | null;
  delivery_status: string;
  invoice_status: string;
  [key: string]: unknown;
}

interface Approval {
  status: string;
  reasons: string[];
  /** The order's gross margin, sent only to whoever is told its cost (null otherwise). */
  margin_percent: string | null;
}

const TERM_FIELDS = orderTermFields("sell");
const SAMPLE_KINDS: [string, string][] = [
  ["", "No: an ordinary order"], ["free", "A free sample: never invoiced"], ["billed", "A billed sample"],
];
const ENDPOINT = "/api/sales/sales-orders/";

function stage(order: Order): number {
  if (order.status === "draft") return 0;
  if (order.invoice_status === "full") return 3;
  if (order.delivery_status === "full") return 2;
  return 1;
}

/** Kept for the sales screens that import it from here. */
export function CustomerPicker(props: Omit<Parameters<typeof PartyPicker>[0], "role">) {
  return <PartyPicker role="customer" {...props} />;
}

/**
 * A sales order from its draft to fully invoiced. While it is a draft
 * everything on it can change; once confirmed it is shipped against and
 * invoiced, and changes to what was promised are the server's to refuse.
 */
export default function OrderForm() {
  const { id } = useParams();
  const isNew = id === "new";
  const navigate = useNavigate();
  const { can } = useAccess();
  const record = useRecord<Order>(ENDPOINT, id);
  const order = record.data;
  const draft = useDraft<Order>(isNew ? ({ customer: null, order_date: today(), reference: "" } as unknown as Order) : order);
  const act = useAct<Order>();
  const lineAct = useAct();
  // An approver, whoever reads the books and whoever reads cost sheets is told the order's cost (O299, O352, O620):
  // asked on any order for them, on a draft for everyone else, whose answer carries no figure.
  const seesCost = can("sales.approve_order") || can("accounting.view_journalentry") || can("manufacturing.view_costsheet");
  const approval = useGet<Approval>(`${ENDPOINT}${order?.id}/approval/`, undefined,
    Boolean(order?.id) && (order?.status === "draft" || seesCost));
  const waiting = approval.data?.status === "pending";

  const refs = useRefs(TERM_FIELDS);
  const brokerRefs = useRefs(ORDER_BROKER_FIELDS);
  if (!isNew && record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  if (!isNew && !order) return <div className="loading">Opening…</div>;

  const editable = isNew || (order?.status === "draft" && can("sales.change_salesorder"));
  const value = draft.value;
  const newLines = ((value as Record<string, unknown>).new_lines as NewLine[] | undefined) ?? [];

  const save = async () => {
    if (isNew) {
      const outcome = await act.run("POST", ENDPOINT, {
        customer: value.customer, order_date: value.order_date, reference: value.reference,
        customer_po_date: value.customer_po_date || null, sample: value.sample ?? "",
        new_lines: newLines.map(lineBody),
      }, { done: "Order created" });
      if (outcome.ok) {
        draft.reset();
        navigate(`/sales/orders/${outcome.data.id}`, { replace: true });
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
      <DocHeader
        back="/sales/orders"
        backLabel="Orders"
        title="New sales order"
        number={order?.number}
        state={order ? order.status : undefined}
        tone={order?.status === "confirmed" ? "confirmed" : order?.status === "cancelled" ? "cancelled" : "draft"}
      >
        {editable && (draft.dirty || isNew) && (
          <ActionButton primary pending={act.pending} onClick={() => void save()}>{isNew ? "Create" : "Save"}</ActionButton>
        )}
        {order?.status === "draft" && !draft.dirty && can("sales.change_salesorder") && (
          <ActionButton primary pending={act.pending} disabled={order.lines.length === 0} onClick={() => void run("confirm", `${order.number || "Order"} confirmed`)}>
            Confirm
          </ActionButton>
        )}
        {order?.status === "draft" && waiting && can("sales.approve_order") && (
          <ActionButton pending={act.pending} onClick={() => void run("approve", "Approved")}>Approve</ActionButton>
        )}
        {order?.status === "confirmed" && order.delivery_status !== "full" && can("sales.add_delivery") && (
          <WarehouseChoice label="Ship" prompt="Ship from" confirm="Draft delivery" pending={act.pending}
            needsOne={owesWithoutAWarehouse(order.lines)}
            go={(warehouse) => void run("ship", "Delivery drafted", (d) => navigate(`/sales/deliveries/${(d as { id: number }).id}`),
              warehouse ? { warehouse } : {})} />
        )}
        {order?.status === "confirmed" && order.invoice_status !== "full" && order.sample !== "free" && can("sales.add_invoice") && (
          <ActionButton pending={act.pending} onClick={() => void run("create_invoice", "Invoice drafted", (inv) => navigate(`/sales/invoices/${(inv as { id: number }).id}`))}>
            Invoice
          </ActionButton>
        )}
        {order && order.status !== "cancelled" && order.lines.length > 0 && !draft.dirty && (
          <>
            {order.status === "confirmed" && <a className="btn" href={`${ENDPOINT}${order.id}/pdf/?kind=acknowledgement`} target="_blank" rel="noopener">Acknowledgement PDF</a>}
            <a className="btn" href={`${ENDPOINT}${order.id}/pdf/?kind=proforma`} target="_blank" rel="noopener">Proforma PDF</a>
            {can("sales.change_salesorder") && order.status === "confirmed" && (
              <ActionButton pending={act.pending} onClick={() => void run("send", "Acknowledgement sent", undefined, { kind: "acknowledgement" })}>Email acknowledgement</ActionButton>
            )}
            {can("sales.change_salesorder") && (
              <ActionButton pending={act.pending} onClick={() => void run("send", "Proforma sent", undefined, { kind: "proforma" })}>Email proforma</ActionButton>
            )}
          </>
        )}
        {order && order.status !== "cancelled" && !order.not_cancellable && can("sales.change_salesorder") && (
          <ActionButton danger pending={act.pending} onClick={() => {
            // What it closed opens again (O722): the server says which quotation and opportunity, in words.
            if (window.confirm(`Cancel ${order.number || "this order"}? It cannot be undone.`)) {
              void act.run("POST", `${ENDPOINT}${order.id}/cancel/`, {}, {
                done: (result) => ["Order cancelled.", ...((result.reopened as string[] | undefined) ?? [])].join(" "),
              });
            }
          }}>
            Cancel order
          </ActionButton>
        )}
      </DocHeader>
      {order && <SmartButtons buttons={orderButtons(order.id)} />}

      {order && order.status !== "cancelled" && <Steps steps={["Draft", "Confirmed", "Shipped", "Invoiced"]} at={stage(order)} />}
      {approval.data?.margin_percent != null && (
        <p className="muted" role="note">Gross margin {quantity(approval.data.margin_percent, 2)}%</p>
      )}
      {order?.status === "draft" && waiting && (approval.data?.reasons.length ?? 0) > 0 && (
        <div className="note warn" role="note">
          <strong>Needs approval before it can be confirmed.</strong>
          <ul>{approval.data!.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
        </div>
      )}

      <Sheet>
        <div className="field-grid">
          <Field label="Customer" errors={draft.errors.customer}>
            {(fid) => editable
              ? <CustomerPicker id={fid} value={(value.customer as number | null) ?? null} invalid={!!draft.errors.customer} onChange={(v) => draft.set("customer", v as never)} />
              : <output id={fid}>{order?.customer_name}</output>}
          </Field>
          <Field label="Order date" errors={draft.errors.order_date}>
            {(fid) => editable
              ? <input id={fid} type="date" value={String(value.order_date ?? "")} onChange={(e) => draft.set("order_date", e.target.value as never)} />
              : <output id={fid}>{date(order?.order_date)}</output>}
          </Field>
          <Field label="Customer's reference" errors={draft.errors.reference}>
            {(fid) => editable
              ? <input id={fid} value={String(value.reference ?? "")} onChange={(e) => draft.set("reference", e.target.value as never)} placeholder="Their PO number" />
              : <output id={fid}>{order?.reference || "—"}</output>}
          </Field>
          <Field label="Their PO date" errors={draft.errors.customer_po_date}>
            {(fid) => editable
              ? <input id={fid} type="date" value={String(value.customer_po_date ?? "")}
                  onChange={(e) => draft.set("customer_po_date", (e.target.value || null) as never)} />
              : <output id={fid}>{order?.customer_po_date ? date(order.customer_po_date) : "—"}</output>}
          </Field>
          {/* A sample (w2-sal, samples): free is never invoiced; either kind's cost goes to samples as it ships. */}
          <Field label="Sample" errors={draft.errors.sample}>
            {(fid) => editable
              ? <select id={fid} value={String(value.sample ?? "")} onChange={(e) => draft.set("sample", e.target.value as never)}>
                  {SAMPLE_KINDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              : <output id={fid}>{SAMPLE_KINDS.find(([key]) => key === (order?.sample ?? ""))?.[1] ?? "—"}</output>}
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
        {/* The broker who brought it and their commission, accrued as each invoice posts (w2-sal, brokers). */}
        {!isNew && <FieldSection title="Broker" fields={orderBrokerFields(can("sales.change_brokerscheme"))} value={value}
          set={(key, next) => draft.set(key, next as never)} errors={draft.errors} editable={editable} refs={brokerRefs} />}
        {/* Which of the customer's sites the goods go to: a grinding unit, a depot. Its own addresses only (g100). */}
        {!isNew && (
          <div className="field-grid">
            <Field label="Ship to" hint={editable ? "One of the customer's addresses; add a new site on the customer first" : undefined}
              errors={draft.errors.shipping_address}>
              {(fid) => editable
                ? <RecordPicker<{ id: number; label: string; one_line: string }> id={fid} endpoint="/api/core/addresses/"
                    fixed={{ party: String(value.customer ?? ""), is_active: "true" }}
                    value={(value.shipping_address as number | null) ?? null}
                    onChange={(next) => draft.set("shipping_address" as never, next as never)}
                    label={(row) => [row.label, row.one_line].filter(Boolean).join(", ")}
                    placeholder="The customer's site" invalid={!!draft.errors.shipping_address} />
                : <output id={fid}>{String(order?.shipping_address_label || "—")}</output>}
            </Field>
          </div>
        )}
        <ExtraFields kind="sales.salesorder" value={value.extra as Record<string, unknown> | undefined} set={(next) => draft.set("extra", next as never)} errors={draft.errors} editable={editable} />
        {draft.errors.non_field_errors && <p className="form-error" role="alert">{draft.errors.non_field_errors.join(" ")}</p>}

        {order && (
          <>
            <Lines
              lines={order.lines}
              endpoint="/api/sales/sales-order-lines/"
              parent="order"
              parentId={order.id}
              withUom
              charges
              theirs
              editable={order.status === "draft" && can("sales.change_salesorder")}
              closable={order.status === "confirmed" && can("sales.change_salesorder")}
              extra={[
                // What the customer's rate contract agreed for it, kept as the line was priced: beside its price.
                { label: "Agreed", render: (line) => (line.rate_contract_code
                  ? `${money(line.contract_price as string)} on ${String(line.rate_contract_code)}` : "") },
                // How each line bills and ships (L22): its own, taken from the item's terms as it was written.
                { label: "Bills", render: (line) => (line.charge ? "" : line.billing_policy === "delivered" ? "As delivered" : "As ordered") },
                { label: "Ships", render: (line) => (line.charge ? "" : line.shipping_policy === "complete" ? "Complete" : "In parts") },
                ...(order.status === "confirmed" ? [
                  { label: "Shipped", render: (line: TradeLine) => quantity(line.quantity_shipped as string) },
                  { label: "Invoiced", render: (line: TradeLine) => quantity(line.quantity_invoiced as string) },
                ] : []),
              ]}
            />
            <Totals rows={[["Untaxed", order.subtotal], ["Tax", order.tax_total], ["Total", order.total, true]]} currency={order.foreign_currency} />
            {order.status === "draft" && can("sales.change_salesorder") && order.lines.some((line) => !line.charge) && (
              // Chosen per line while the order is a draft (O840): blank bills as the order does and ships in parts.
              // The server refuses a change once the line has invoiced or shipped what the old terms gave.
              <table className="terms-of-lines">
                <caption>How each line bills and ships</caption>
                <thead><tr><th scope="col">Line</th><th scope="col">Bills</th><th scope="col">Ships</th></tr></thead>
                <tbody>
                  {order.lines.filter((line) => !line.charge).map((line) => (
                    <tr key={line.id}>
                      <td>{line.label || line.description}</td>
                      <td>
                        <select aria-label={`Bills ${line.label || line.description}`} value={String(line.invoice_policy ?? "")}
                          disabled={lineAct.pending}
                          onChange={(event) => void lineAct.run("PATCH", `/api/sales/sales-order-lines/${line.id}/`,
                            { invoice_policy: event.target.value }, { done: "Billing changed" })}>
                          <option value="">As the order does</option>
                          <option value="ordered">As ordered</option>
                          <option value="delivered">As delivered</option>
                        </select>
                      </td>
                      <td>
                        <select aria-label={`Ships ${line.label || line.description}`} value={String(line.shipping_policy || "parts")}
                          disabled={lineAct.pending}
                          onChange={(event) => void lineAct.run("PATCH", `/api/sales/sales-order-lines/${line.id}/`,
                            { shipping_policy: event.target.value }, { done: "Shipping changed" })}>
                          <option value="parts">In parts</option>
                          <option value="complete">Complete</option>
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
        {isNew && (
          <>
            <NewLines lines={newLines} onChange={(next) => draft.set("new_lines" as never, next as never)} errors={draft.errors} withUom charges />
            <p className="muted">Add its lines, then create it: the order and its lines are saved together, or not at all.</p>
          </>
        )}
      </Sheet>

      {order && order.status === "confirmed" && (
        <div className="related">
          <RelatedList title="Deliveries" endpoint="/api/sales/deliveries/" permission="sales.view_delivery" query={{ sales_order: order.id }}
            href={(row) => `/sales/deliveries/${row.id}`}
            cells={(row) => [String(row.number || "Draft"), date(String(row.delivery_date)), row.posted ? "Posted" : "Draft"]} />
          <RelatedList title="Invoices" endpoint="/api/sales/invoices/" permission="sales.view_invoice" query={{ sales_order: order.id }}
            href={(row) => `/sales/invoices/${row.id}`}
            cells={(row) => [String(row.number || "Draft"), date(String(row.invoice_date)), money(String(row.total))]} />
        </div>
      )}
      {order && <Trail model="sales.salesorder" id={order.id} />}
    </article>
  );
}
