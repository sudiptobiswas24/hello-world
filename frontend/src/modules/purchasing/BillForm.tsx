import { Link, useNavigate, useParams } from "react-router";
import { Trail } from "../../views/Trail";

import { useAct, useRecord, useRows } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ExtraFields } from "../../forms/ExtraFields";
import { useAsk } from "../../forms/Ask";
import { useDeleteDraft } from "../../forms/deleteDraft";
import { ActionButton, DocHeader, Sheet, Totals } from "../../forms/Document";
import { Field, today } from "../../forms/fields";
import { Lines, NewLines, lineBody, type NewLine, type TradeLine } from "../../forms/Lines";
import { PartyPicker } from "../../forms/PartyPicker";
import { RecordPicker } from "../../forms/RecordPicker";
import { OldSupplyNote } from "../../forms/OldSupplyNote";
import { useDraft } from "../../forms/useDraft";
import { minus, positive } from "../../lib/decimal";
import { date, money, quantity } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { RecordPanel, type PanelDef } from "../../views/RecordScreen";
import { billState } from "./Bills";
import { CapitaliseLine } from "./CapitaliseLine";

/** A transporter's freight bill, matched to the deliveries it charges for: each is charged for once. */
const CARRIED: PanelDef = {
  title: "Deliveries carried", permission: "sales.view_delivery", endpoint: "", query: () => ({}),
  rows: (bill) => ((bill.carried as Record<string, unknown>[]) ?? []).map((row) => ({ ...row, id: Number(row.id), bill: bill.id })),
  columns: [
    { key: "number", label: "Delivery" },
    { key: "date", label: "Date", kind: "date", width: "8rem" },
    { key: "lr_number", label: "LR", width: "9rem" },
    // A charge made in error, taken back by a posted debit note naming it: the delivery may be charged again.
    { key: "taken_back_on", label: "Taken back on", width: "10rem" },
  ],
  adder: {
    label: "Add a delivery", permission: "purchasing.change_bill",
    url: (bill) => `/api/purchasing/bills/${String(bill.id)}/carried/`,
    // The deliveries no freight bill charges for now, one taken back by a debit note among them: read from
    // purchasing, which knows what was taken back, not from the delivery list's "ever charged".
    fields: (bill) => [{ key: "delivery", label: "Delivery", kind: "pick", pick: {
      endpoint: "/api/purchasing/purchasing-reports/unbilled-freight/", permission: "purchasing.view_bill",
      query: { transporter: String(bill.vendor) },
      label: (row: Record<string, unknown>) => `${String(row.number)} · ${String(row.customer_name)} · ${String(row.lr_number || "no LR")}` } }],
    body: (values) => values,
    // Posted, what it charges for stands (O723): a charge made in error is a debit note naming the delivery.
    when: (bill) => !bill.debits && !bill.posted,
  },
  remover: {
    permission: "purchasing.change_bill",
    url: (row) => `/api/purchasing/bills/${String(row.bill)}/carried/?delivery=${String(row.delivery)}`,
    when: (bill) => !bill.posted,
  },
};

/**
 * A debit note on a freight bill naming the deliveries it charged in error: once the note posts, each reads as
 * unbilled again and may be carried on the bill that owes it. Named and taken off while the note is a draft.
 */
const RELEASED: PanelDef = {
  title: "Deliveries taken back", permission: "sales.view_delivery", endpoint: "", query: () => ({}),
  rows: (note) => ((note.released as Record<string, unknown>[]) ?? []).map((row) => ({ ...row, id: Number(row.id), note: note.id })),
  columns: [
    { key: "number", label: "Delivery" },
    { key: "date", label: "Date", kind: "date", width: "8rem" },
    { key: "lr_number", label: "LR", width: "9rem" },
  ],
  adder: {
    label: "Take back a delivery", permission: "purchasing.change_bill",
    url: (note) => `/api/purchasing/bills/${String(note.id)}/released/`,
    fields: (note) => [{ key: "delivery", label: "Delivery", kind: "choice",
      choices: ((note.releasable as Record<string, unknown>[]) ?? []).map((row) =>
        [String(row.delivery), `${String(row.number)} · ${String(row.lr_number || "no LR")}`] as [string, string]) }],
    body: (values) => ({ delivery: Number(values.delivery) }),
    when: (note) => !note.posted && ((note.releasable as unknown[]) ?? []).length > 0,
  },
  remover: {
    permission: "purchasing.change_bill",
    url: (row) => `/api/purchasing/bills/${String(row.note)}/released/?delivery=${String(row.delivery)}`,
    when: (note) => !note.posted,
  },
};

/**
 * Each line against its order: ordered, received net of returns and billed, the prices beside each other and the
 * difference, for whoever checks a bill before it is posted or paid. A line with no order is said to have none.
 */
const MATCHED: PanelDef = {
  title: "Against the order", permission: "purchasing.view_bill", endpoint: "", query: () => ({}),
  read: { path: (bill) => `/api/purchasing/bills/${String(bill.id)}/match_report/`,
    rows: (data) => (data as Record<string, unknown>[]).map((row) => ({ ...row, id: Number(row.line) })) },
  columns: [
    { key: "label", label: "Line" },
    { key: "quantity_ordered", label: "Ordered", kind: "quantity", width: "8rem",
      render: (row) => (row.matched ? quantity(String(row.quantity_ordered)) : "No order") },
    { key: "quantity_received", label: "Received", kind: "quantity", width: "8rem" },
    { key: "quantity_billed", label: "Billed", kind: "quantity", width: "8rem" },
    { key: "price_ordered", label: "Price ordered", kind: "money", width: "9rem" },
    { key: "price_billed", label: "Price billed", kind: "money", width: "9rem" },
    { key: "price_variance", label: "Difference", kind: "money", width: "8rem" },
    { key: "billed_not_held", label: "Billed, not held", kind: "quantity", width: "8rem" },
  ],
};

interface Bill {
  id: number;
  number: string;
  vendor: number | null;
  vendor_name: string;
  bill_date: string;
  // The day it must be paid by: the terms', or the MSME Act's when that comes first (O498).
  due_date: string | null;
  // The terms' own day, shown beside it only when the Act brings the bill forward.
  terms_due_date: string | null;
  // The day of acceptance the MSME Act counts from, for a micro or small vendor's posted bill.
  accepted_on: string | null;
  reference: string;
  /** On a debit note: the supplier's credit note that answers it, recorded when it arrives (O159). */
  supplier_note_number: string;
  supplier_note_date: string | null;
  purchase_order: number | null;
  debits: number | null;
  posted: boolean;
  is_prepayment: boolean;
  is_opening_balance: boolean;
  lines: TradeLine[];
  subtotal: string;
  tax_total: string;
  /** TCS the supplier collected (section 206C), part of the total and claimed back by the plant. */
  tcs_amount: string;
  tcs_section: string;
  tcs_account: number | null;
  total: string;
  /** The currency its amounts are in when it is not the base; null for the base (O611). */
  foreign_currency?: string | null;
  amount_paid: string;
  amount_debited: string;
  amount_due: string;
  settlement_status: string;
  /** The month whose GSTR-3B reports it, kept as it posted (O727). */
  reported_in: string;
  /** A draft dated in a month whose GSTR-3B is filed: the month a late post reports it in; else empty. */
  late_into: string;
  [key: string]: unknown;
}

interface Allocation {
  id: number;
  bill: number;
  payment: number;
  payment_number: string;
  amount: string;
}

const ENDPOINT = "/api/purchasing/bills/";

/**
 * A vendor's bill or a debit note against one: the mirror of an invoice.
 * A draft is checked against what was ordered and received and posted;
 * what a posted bill charged is corrected by a debit note, never edited.
 */
export default function BillForm() {
  const { id } = useParams();
  const isNew = id === "new";
  const navigate = useNavigate();
  const { can } = useAccess();
  const act = useAct<Bill>();
  // Deleting, the record is not read again: every write reads the screen's queries again, and a deleted draft's
  // record and trail would answer 404 before the list was shown.
  const { gone, remove: removeDraft } = useDeleteDraft(act.run, "/purchasing/bills");
  const record = useRecord<Bill>(ENDPOINT, gone ? undefined : id);
  const bill = record.data;
  const draft = useDraft<Bill>(isNew ? ({ vendor: null, bill_date: today(), reference: "" } as unknown as Bill) : bill);
  const { ask, dialog } = useAsk();
  const seesPayments = can("purchasing.view_billpayment");
  const allocations = useRows<Allocation>("/api/purchasing/bill-payments/", { bill: bill?.id }, Boolean(bill?.posted) && seesPayments);

  if (!isNew && record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  if (!isNew && !bill) return <div className="loading">{gone ? "Deleting…" : "Opening…"}</div>;

  const editable = isNew || (!bill!.posted && can("purchasing.change_bill"));
  const value = draft.value;
  const newLines = ((value as Record<string, unknown>).new_lines as NewLine[] | undefined) ?? [];
  const state = bill ? billState(bill) : undefined;
  const title = bill?.debits ? "Debit note" : "Bill";

  const save = async () => {
    if (isNew) {
      const outcome = await act.run("POST", ENDPOINT, {
        vendor: value.vendor, bill_date: value.bill_date, reference: value.reference,
        // The supplier's TCS (section 206C), as its invoice shows it (O234, review F10).
        ...(value.tcs_amount ? { tcs_amount: value.tcs_amount, tcs_section: value.tcs_section ?? "", tcs_account: value.tcs_account ?? null } : {}),
        new_lines: newLines.map(lineBody),
      }, { done: "Bill created" });
      if (outcome.ok) {
        draft.reset();
        navigate(`/purchasing/bills/${outcome.data.id}`, { replace: true });
      } else draft.failed(outcome.error);
      return;
    }
    const outcome = await act.run("PATCH", `${ENDPOINT}${bill!.id}/`, draft.changes, { done: "Saved" });
    if (outcome.ok) draft.reset();
    else draft.failed(outcome.error);
  };

  // A supplier's invoice dated in a month whose GSTR-3B is filed is posted late: reported, and its credit claimed,
  // in the month the server names (Bill.post late, O727). Post sent {} only, so it could never be posted (drive gst1).
  const post = () => {
    const late = bill!.late_into;
    if (late && !window.confirm(`${date(bill!.bill_date)} is in a month whose GSTR-3B is filed. Post it late: reported, `
      + `and its credit claimed, in GSTR-3B ${late}?`)) return;
    void act.run("POST", `${ENDPOINT}${bill!.id}/post_bill/`, late ? { late: true } : {}, {
      done: (result) => `${(result as Bill).number} posted${late ? `, reported in ${late}` : ""}`,
    });
  };
  // A draft made by mistake is deleted (Bill.delete refuses a posted one), freeing its supplier's invoice number.
  const remove = () => removeDraft(`${ENDPOINT}${bill!.id}/`, title.toLowerCase());
  const debit = async () => {
    // A prepayment is taken back by amount: part of what is left, or all of it.
    let body: Record<string, unknown> = {};
    // Debited whole, a freight bill charges for none of its deliveries: the note takes back each it still charges,
    // so each may be carried on the bill that owes it (review of O723).
    const charged = ((bill as unknown as { carried?: { delivery: number; number: string; taken_back_on: string }[] })
      .carried ?? []).filter((row) => !row.taken_back_on);
    if (bill!.is_prepayment) {
      const said = await ask({ title: `Debit note on ${bill!.number}`, submit: "Post the debit note",
        note: "A debit note is posted at once.",
        fields: [{ key: "amount", label: "Amount to take back", kind: "money", hint: "Leave it empty for all that is left" }] });
      if (said === null) return;
      if (said.amount) body = { amount: said.amount };
    } else if (!window.confirm(`Debit all of ${bill!.number}? A debit note is posted at once.`
      + (charged.length ? ` It takes back ${charged.map((row) => row.number).join(", ")}: each may then be carried on`
        + " the bill that owes it." : ""))) return;
    else if (charged.length) body = { take_back: charged.map((row) => row.delivery) };
    const outcome = await act.run("POST", `${ENDPOINT}${bill!.id}/debit_note/`, body, {
      done: (result) => `Debit note ${(result as Bill).number} posted`,
    });
    if (outcome.ok) navigate(`/purchasing/bills/${outcome.data.id}`);
  };

  // Part of a bill (O831): a draft debit note of all that is left, whose lines are cut to what goes back and, on a
  // freight bill, the deliveries it charged in error named on it ("Deliveries taken back"), then posted as a bill is.
  // The Debit note button debits the whole and posts at once.
  const draftDebit = async () => {
    const outcome = await act.run("POST", `${ENDPOINT}${bill!.id}/debit_note/`, { draft: true }, {
      done: "Debit note drafted: cut its lines to what goes back, name the deliveries it takes back, then post it",
    });
    if (outcome.ok) navigate(`/purchasing/bills/${outcome.data.id}`);
  };

  // A draft whose lines took the vendor's taxes under a position the vendor has since left is refused at posting
  // (O446) until they are taken again: lines typed with their own taxes are left as typed.
  const retake = () => void act.run("POST", `${ENDPOINT}${bill!.id}/retake_taxes/`, {}, {
    done: "Taxes taken again under the vendor's position now",
  });

  // The supplier's credit note answering a debit note, recorded when it arrives, posted or not (O159). Recorded on a
  // posted note it is a fact: corrected only with a reason the history keeps, never cleared.
  const supplierNote = async () => {
    const correcting = bill!.posted && Boolean(bill!.supplier_note_number);
    const said = await ask({ title: "The supplier's credit note", submit: correcting ? "Correct it" : "Record it",
      note: correcting ? `Recorded as ${bill!.supplier_note_number}; corrected only with a reason.` : undefined,
      fields: [
        { key: "supplier_note_number", label: "Its number", initial: bill!.supplier_note_number || "" },
        { key: "supplier_note_date", label: "Its date", kind: "date", initial: bill!.supplier_note_date },
        ...(correcting ? [{ key: "reason", label: "Why it is corrected" }] : []),
      ] });
    if (said === null) return;
    void act.run("POST", `${ENDPOINT}${bill!.id}/supplier_note/`, said, {
      done: "Supplier's credit note recorded",
      labels: { supplier_note_number: "Its number", supplier_note_date: "Its date", reason: "Why it is corrected" },
    });
  };

  const deductTds = () => {
    if (!window.confirm(`Deduct TDS on ${bill!.number} under the vendor's section? It is taken off what the bill owes.`)) return;
    void act.run("POST", `${ENDPOINT}${bill!.id}/deduct_tds/`, {}, { done: "TDS deducted" });
  };

  return (
    <article className="doc">
      <DocHeader back="/purchasing/bills" backLabel="Bills" title={isNew ? "New bill" : title}
        number={bill?.number || (bill ? `Draft ${title.toLowerCase()}` : undefined)} state={state?.label} tone={state?.tone}>
        {editable && (draft.dirty || isNew) && (
          <ActionButton primary pending={act.pending} onClick={() => void save()}>{isNew ? "Create" : "Save"}</ActionButton>
        )}
        {bill && !bill.posted && !draft.dirty && can("purchasing.post_bill") && (
          <ActionButton primary pending={act.pending} disabled={bill.lines.length === 0} onClick={post}>
            {bill.late_into ? `Post late, into ${bill.late_into}` : "Post"}
          </ActionButton>
        )}
        {bill && !bill.posted && !draft.dirty && bill.lines.length > 0 && can("purchasing.change_bill") && (
          <ActionButton pending={act.pending} onClick={retake}>Re-take taxes</ActionButton>
        )}
        {bill && !bill.posted && can("purchasing.delete_bill") && (
          <ActionButton pending={act.pending} onClick={() => void remove()}>Delete draft</ActionButton>
        )}
        {bill?.posted && !bill.debits && can("purchasing.post_bill") && positive(minus(bill.total, bill.amount_debited)) && (
          <ActionButton pending={act.pending} onClick={() => void debit()}>Debit note</ActionButton>
        )}
        {bill?.posted && !bill.debits && !bill.is_prepayment && can("purchasing.post_bill") && can("purchasing.change_bill")
          && positive(minus(bill.total, bill.amount_debited)) && (
          <ActionButton pending={act.pending} onClick={() => void draftDebit()}>Debit part</ActionButton>
        )}
        {bill?.debits && !draft.dirty && can("purchasing.post_bill") && (
          <ActionButton pending={act.pending} onClick={() => void supplierNote()}>
            {bill.supplier_note_number ? "Correct the supplier's note" : "Supplier's credit note"}
          </ActionButton>
        )}
        {bill?.posted && !bill.debits && !bill.is_prepayment && positive(bill.amount_due) && can("purchasing.add_tdsdeduction") && (
          <ActionButton pending={act.pending} onClick={deductTds}>Deduct TDS</ActionButton>
        )}
        {bill?.posted && !bill.debits && positive(bill.amount_due) && can("accounting.add_payment") && (
          <Link className="btn" to={`/purchasing/payments/new?vendor=${bill.vendor}&bill=${bill.id}`}>Pay</Link>
        )}
      </DocHeader>
      {dialog}

      <Sheet>
        <div className="field-grid">
          <Field label="Vendor" errors={draft.errors.vendor}>
            {(fid) => editable
              ? <PartyPicker role="vendor" id={fid} value={(value.vendor as number | null) ?? null} invalid={!!draft.errors.vendor} onChange={(v) => draft.set("vendor", v as never)} />
              : <output id={fid}>{bill?.vendor_name}</output>}
          </Field>
          <Field label="Date" errors={draft.errors.bill_date}
            hint={bill?.late_into ? `Its month's GSTR-3B is filed: posted late, it is reported in ${bill.late_into}.`
              : bill?.posted && bill.reported_in && bill.reported_in !== bill.bill_date.slice(0, 7)
                ? `Posted late: reported in GSTR-3B ${bill.reported_in}.` : undefined}>
            {(fid) => editable
              ? <input id={fid} type="date" value={String(value.bill_date ?? "")} onChange={(e) => draft.set("bill_date", e.target.value as never)} />
              : <output id={fid}>{date(bill?.bill_date)}</output>}
          </Field>
          <Field label="Due" errors={[]}
            hint={bill?.due_date && bill.terms_due_date && bill.terms_due_date !== bill.due_date
              ? `By the MSME Act: 45 days from acceptance${bill.accepted_on ? ` on ${date(bill.accepted_on)}` : ""} at most. The terms said ${date(bill.terms_due_date)}.`
              : bill?.accepted_on ? `MSME Act: accepted on ${date(bill.accepted_on)}.` : undefined}>
            {(fid, described) => <output id={fid} aria-describedby={described}>{bill?.due_date ? date(bill.due_date) : "Set when posted"}</output>}
          </Field>
          <Field label="Their invoice number" hint="As printed on the vendor's invoice" errors={draft.errors.reference}>
            {(fid, described) => editable
              ? <input id={fid} aria-describedby={described} value={String(value.reference ?? "")} onChange={(e) => draft.set("reference", e.target.value as never)} />
              : <output id={fid}>{bill?.reference || "—"}</output>}
          </Field>
          {(editable || (bill && bill.tcs_section)) && (
            <Field label="TCS collected" hint="Tax the supplier collected at source on this bill (206C), as its invoice shows it" errors={draft.errors.tcs_amount}>
              {(fid, described) => editable
                ? <input id={fid} aria-describedby={described} inputMode="decimal" value={String(value.tcs_amount ?? "")} onChange={(e) => draft.set("tcs_amount", e.target.value as never)} />
                : <output id={fid}>{money(bill?.tcs_amount)}</output>}
            </Field>
          )}
          {editable && (
            <Field label="TCS section" hint="As the supplier's invoice names it: 206C(1F)" errors={draft.errors.tcs_section}>
              {(fid) => <input id={fid} value={String(value.tcs_section ?? "")} onChange={(e) => draft.set("tcs_section", e.target.value as never)} />}
            </Field>
          )}
          {editable && (
            <Field label="TCS receivable account" hint="Where the collection waits until the plant claims it" errors={draft.errors.tcs_account}>
              {(fid) => <RecordPicker<{ id: number; code: string; name: string }> id={fid} ariaLabel="TCS receivable account"
                endpoint="/api/accounting/accounts/" fixed={{ holds_money: "false" }} value={(value.tcs_account as number | null) ?? null}
                label={(row) => `${row.code} ${row.name}`} invalid={!!draft.errors.tcs_account}
                onChange={(next) => draft.set("tcs_account", next as never)} />}
            </Field>
          )}
          {bill?.purchase_order && (
            <Field label="From order">{(fid) => <output id={fid}><Link to={`/purchasing/orders/${bill.purchase_order}`}>Open the order</Link></output>}</Field>
          )}
          {bill?.debits && (
            <Field label="Debits">{(fid) => <output id={fid}><Link to={`/purchasing/bills/${bill.debits}`}>Open the bill</Link></output>}</Field>
          )}
          {bill?.debits && (
            <Field label="Supplier's credit note" hint="Their note answering this one, as GSTR-2B pairs it">
              {(fid, described) => <output id={fid} aria-describedby={described}>
                {bill.supplier_note_number
                  ? `${bill.supplier_note_number}${bill.supplier_note_date ? ` of ${date(bill.supplier_note_date)}` : ""}`
                  : "Not yet received"}
              </output>}
            </Field>
          )}
        </div>
        <ExtraFields kind="purchasing.bill" value={value.extra as Record<string, unknown> | undefined} set={(next) => draft.set("extra", next as never)} errors={draft.errors} editable={editable} />
        {["payable_account", "non_field_errors"].map((key) => draft.errors[key] && (
          <p key={key} className="form-error" role="alert">{draft.errors[key]!.join(" ")}</p>
        ))}

        {bill && (
          <>
            <Lines lines={bill.lines} endpoint="/api/purchasing/bill-lines/" parent="bill" parentId={bill.id} side="purchase" charges
              editable={!bill.posted && can("purchasing.change_bill")} centres={can("accounting.view_costcentre")} />
            <Totals rows={[
              ["Untaxed", bill.subtotal], ["Tax", bill.tax_total],
              ...(bill.tcs_amount && !/^-?0(\.0+)?$/.test(bill.tcs_amount) ? [
                [`TCS collected${bill.tcs_section ? ` (${bill.tcs_section})` : ""}`, bill.tcs_amount] as [string, string],
              ] : []),
              ["Total", bill.total, true],
              ...(bill.posted && !bill.debits ? [
                ["Paid", bill.amount_paid] as [string, string],
                ["Debited", bill.amount_debited] as [string, string],
                ["Due now", bill.amount_due, true] as [string, string, boolean],
              ] : []),
            ]} currency={bill.foreign_currency} />
          </>
        )}
        {isNew && (
          <>
            <NewLines lines={newLines} onChange={(next) => draft.set("new_lines" as never, next as never)} errors={draft.errors} side="purchase" charges />
            <p className="muted">Add its lines, then create it: the bill and its lines are saved together. A bill for an order is raised from the order, so it is checked against what arrived.</p>
          </>
        )}
        {bill?.is_opening_balance && (
          <p className="note" role="note">Brought in from the old system: {bill.reference}, what was still owing on it. A debit note with GST on it, for short weight or a rate difference, takes the input tax back; the Debit note button only clears the balance.</p>
        )}
      </Sheet>

      {bill?.posted && bill.is_opening_balance && (
        <OldSupplyNote endpoint={ENDPOINT} id={bill.id} path="debit_old_supply" permission="purchasing.post_bill"
          title="Debit note with GST" accountField="expense_account" accountType="expense"
          askValue valueLabel="What the old bill was for in all, if known"
          href={(id) => `/purchasing/bills/${id}`} />
      )}

      {bill?.posted && !bill.debits && !bill.is_prepayment && <CapitaliseLine billId={bill.id} lines={bill.lines} />}

      {bill && !bill.debits && bill.purchase_order && (
        <RecordPanel panel={MATCHED} record={bill as unknown as Record<string, unknown> & { id: number }} />
      )}

      {bill && !bill.debits && (bill.lines.some((line) => line.charge) || ((bill as unknown as { carried?: unknown[] }).carried ?? []).length > 0) && (
        <RecordPanel panel={CARRIED} record={bill as unknown as Record<string, unknown> & { id: number }} />
      )}

      {bill?.debits && ((bill as unknown as { released?: unknown[] }).released?.length
        || (!bill.posted && (bill as unknown as { releasable?: unknown[] }).releasable?.length)) ? (
        <RecordPanel panel={RELEASED} record={bill as unknown as Record<string, unknown> & { id: number }} />
      ) : null}

      {bill?.posted && seesPayments && (
        <section className="related-list">
          <h2>Payments applied</h2>
          {allocations.data?.length ? (
            <ul>
              {allocations.data.map((row) => (
                <li key={row.id}>
                  {can("accounting.view_payment")
                    ? <Link to={`/purchasing/payments/${row.payment}`}>{row.payment_number || "Payment"}</Link>
                    : <span>{row.payment_number || "Payment"}</span>}
                  <span>{money(row.amount)}</span>
                </li>
              ))}
            </ul>
          ) : <p className="muted">{allocations.isPending ? "…" : "None yet."}</p>}
        </section>
      )}
      {bill && <Trail model="purchasing.bill" id={bill.id} />}
    </article>
  );
}
