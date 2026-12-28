import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { useAct, usePage, useRecord } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { useAsk } from "../../forms/Ask";
import { ActionButton, DocHeader, Sheet } from "../../forms/Document";
import { DecimalInput, Field, today } from "../../forms/fields";
import { Pager } from "../../forms/Pager";
import { useDraft } from "../../forms/useDraft";
import { least, positive } from "../../lib/decimal";
import { date, money } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { PartyPicker, type PartyRole } from "../../forms/PartyPicker";
import { RecordPicker } from "../../forms/RecordPicker";
import { Trail } from "../../views/Trail";

interface Payment {
  id: number;
  number: string;
  party: number | null;
  party_name: string;
  payment_date: string;
  amount: string;
  reference: string;
  memo: string;
  posted: boolean;
  voided: boolean;
  bank_account: number | null;
  bank_account_name: string;
  /** What is left to apply, as the server adds it up. */
  unallocated: string;
  /** How it moved; a cheque names its number and the date on it, and is held as a draft until that date (L19). */
  instrument?: string;
  cheque_number?: string;
  cheque_date?: string | null;
  drawn_on?: string;
  received_on?: string | null;
  bounced_on?: string | null;
  bounce_charges?: string | null;
  [key: string]: unknown;
}

const INSTRUMENTS: [string, string][] = [["", "Not said"], ["cheque", "Cheque"], ["transfer", "Bank transfer (NEFT, RTGS, UPI)"], ["cash", "Cash"], ["draft", "Demand draft"]];

interface Allocation {
  id: number;
  /** What this row's payment earns of the document's early-settlement discount; offered only when some. */
  discount_earned?: string;
  invoice?: number;
  invoice_number?: string;
  bill?: number;
  bill_number?: string;
  payment: number;
  amount: string;
}

interface OpenInvoice {
  id: number;
  number: string;
  invoice_date: string;
  due_date: string | null;
  amount_due: string;
}

const ENDPOINT = "/api/accounting/payments/";
/** Where money is: the server refuses any other account, and a closed one. */
const MONEY = { holds_money: "true", is_active: "true" };
/**
 * What a payment this person records may stand against, as the server works it out and refuses the rest
 * (accounting.money.accounts_a_payment_may_settle): what vendors and customers are owed for anyone; what payroll owes
 * and any other account but income, expense and the books' opening only for whoever may post a journal entry.
 * The picker offered any account not money, and the AP Manager booked inventory, sales and net pay from here.
 */
const SETTLES = { settled_by_payment: "true", is_active: "true" };
/** For one of the staff, who owe and are owed nothing on a trade account. */
const SETTLES_FOR_STAFF = { settled_by_payment: "staff", is_active: "true" };
/**
 * Staff are paid, and pay back, as parties in the employee role: a leaver's settlement, a salary, an advance (hr0);
 * a salary handed back, an advance or a final pay's shortfall repaid.
 */
const STAFF = { role_assignments__role: "employee", is_active: "true" };
const EXPENSE = { account_type: "expense", is_active: "true" };

/** Which way the money went, and what it is put against. */
export interface MoneyConfig {
  direction: "receipt" | "disbursement";
  role: PartyRole;
  base: string; // "/sales/receipts"
  plural: string; // "Money received"
  noun: string; // "receipt"
  dateLabel: string; // "Received on"
  /** The documents it settles: invoices, or bills. */
  field: "invoice" | "bill";
  documents: string; // "/api/sales/invoices/"
  documentHref: (id: number) => string;
  allocations: string; // "/api/sales/invoice-payments/"
  /** The permissions on allocations and on the documents, in that app. */
  app: "sales" | "purchasing";
  /** The documents' control account: only those booked where the money was can take it. */
  account: "receivable_account" | "payable_account";
}

/** The words that differ with the way the money went: who it moved with, and what an empty Settles box books. */
const SIDE = {
  disbursement: {
    party: "Paid to", trade: "A vendor", tradeAccount: "Trade payables", emptyHint: "Empty: what vendors are owed",
    staffHint: "Net pay payable for pay or a leaver's settlement; staff advances for an advance",
  },
  receipt: {
    party: "Received from", trade: "A customer", tradeAccount: "Trade receivables", emptyHint: "Empty: what customers owe",
    staffHint: "Net pay payable for pay handed back; the account an advance or a shortfall was booked to, for one repaid",
  },
} as const;

/**
 * Money a customer paid, or money paid to a vendor: recorded, posted to
 * the bank, then applied to the invoices or bills it settles. What is
 * applied can be moved later; what was posted cannot be edited, only
 * voided (a bounced cheque), which puts the documents back to owing.
 */
export function PaymentForm({ config }: { config: MoneyConfig }) {
  const { id } = useParams();
  const [params] = useSearchParams();
  const isNew = id === "new";
  const navigate = useNavigate();
  const { can } = useAccess();
  // Being deleted: nothing on the page reads it again, or every panel asked for it after it was gone (404s).
  const [deleting, setDeleting] = useState(false);
  const record = useRecord<Payment>(ENDPOINT, deleting ? undefined : id);
  const payment = record.data;
  // Money out goes to a vendor and money in comes from a customer, or either moves with one of the staff against what
  // payroll owes them or they owe (hr0): Money paid picked vendors only and sent no account, so a leaver's settlement
  // could never be paid from a screen, and Money received had no box at all, so a salary handed back or a shortfall
  // repaid could not be recorded (the server refuses one from staff that does not say what it settles).
  // Either is booked against an account of payroll's, which the server lets only whoever may post a journal entry
  // book (the Controller, who posts the pay run and pays a leaver's settlement): nobody else is offered it.
  const side = SIDE[config.direction];
  const withStaff = can("accounting.post_journalentry");
  const [toStaff, setToStaff] = useState(withStaff && Boolean(params.get("employee")));
  const presetParty = Number(params.get(toStaff ? "employee" : config.role)) || null;
  const draft = useDraft<Payment>(isNew ? ({
    party: presetParty, payment_date: today(), amount: params.get("amount") ?? "", reference: "",
    counterpart_account: Number(params.get("counterpart_account")) || null,
  } as unknown as Payment) : payment);
  const act = useAct<Payment>();
  const { ask, dialog } = useAsk();
  const [chargesAccount, setChargesAccount] = useState<number | null>(null);

  if (deleting) return <div className="loading">Deleting…</div>;
  if (!isNew && record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  if (!isNew && !payment) return <div className="loading">Opening…</div>;

  const value = draft.value;
  const editable = isNew || (!payment!.posted && can("accounting.change_payment"));
  const readsAccounts = can("accounting.view_account");

  const record_ = async (andPost: boolean) => {
    const outcome = isNew
      ? await act.run("POST", ENDPOINT, {
          party: value.party, direction: config.direction, payment_date: value.payment_date,
          amount: value.amount, reference: value.reference, instrument: value.instrument ?? "",
          ...(value.instrument === "cheque" ? { cheque_number: value.cheque_number ?? "", cheque_date: value.cheque_date || null,
            drawn_on: value.drawn_on ?? "", received_on: value.received_on || null } : {}),
          // Left out, the company's bank, and what the company's customers or vendors are owed.
          ...(value.bank_account ? { bank_account: value.bank_account } : {}),
          ...(value.counterpart_account ? { counterpart_account: value.counterpart_account } : {}),
        }, { done: `${config.noun[0]!.toUpperCase()}${config.noun.slice(1)} recorded` })
      : await act.run("PATCH", `${ENDPOINT}${payment!.id}/`, draft.changes, { done: "Saved" });
    if (!outcome.ok) {
      draft.failed(outcome.error);
      return;
    }
    draft.reset();
    const saved = outcome.data;
    if (andPost) await act.run("POST", `${ENDPOINT}${saved.id}/post_payment/`, {}, { done: `${saved.number || config.noun} posted to the bank` });
    if (isNew) {
      const document = params.get(config.field);
      navigate(`${config.base}/${saved.id}${document ? `?${config.field}=${document}` : ""}`, { replace: true });
    }
  };

  const cheque = payment?.instrument === "cheque";
  const receipt = config.direction === "receipt";
  // A cheque has two days of its own besides the date on it: the payment's date, which deposit moves to the day the
  // money moves, and the day the cheque changed hands. Both read "Received on" on a receipt, and nobody could tell
  // which was which.
  const showsCheque = value.instrument === "cheque" || cheque;
  const dateLabel = !showsCheque ? config.dateLabel : payment?.posted ? (receipt ? "Deposited on" : "Presented on") : "Recorded on";
  const dateHint = showsCheque && editable ? `It moves to the day the cheque is ${receipt ? "deposited" : "presented"}` : undefined;
  const state = payment ? (payment.bounced_on ? "Returned unpaid" : payment.voided ? "Void" : payment.posted ? "Posted" : cheque ? "Cheque held" : "Draft") : undefined;
  return (
    <article className="doc">
      <DocHeader back={config.base} backLabel={config.plural} title={`New ${config.noun}`} number={payment?.number || (payment ? `Draft ${config.noun}` : undefined)}
        state={state} tone={payment?.voided ? "cancelled" : payment?.posted ? "done" : "draft"}>
        {editable && (draft.dirty || isNew) && (
          <>
            <ActionButton pending={act.pending} onClick={() => void record_(false)}>{isNew ? "Save as draft" : "Save"}</ActionButton>
            {can("accounting.post_payment") && <ActionButton primary pending={act.pending} onClick={() => void record_(true)}>{isNew ? "Record and post" : "Save and post"}</ActionButton>}
          </>
        )}
        {payment && !payment.posted && !draft.dirty && can("accounting.post_payment") && !cheque && (
          <ActionButton primary pending={act.pending} onClick={() => void act.run("POST", `${ENDPOINT}${payment.id}/post_payment/`, {}, { done: "Posted to the bank" })}>Post</ActionButton>
        )}
        {payment && !payment.posted && !draft.dirty && can("accounting.post_payment") && cheque && (
          <ActionButton primary pending={act.pending} onClick={async () => {
            const said = await ask({ title: config.direction === "receipt" ? "Deposit the cheque" : "The cheque is presented", submit: "Deposit",
              note: `Not before the date on it, ${date(payment.cheque_date ?? "")}.`,
              fields: [{ key: "date", label: "Deposited on", kind: "date" }] });
            if (said) void act.run("POST", `${ENDPOINT}${payment.id}/deposit/`, said, { done: "Deposited: posted to the bank" });
          }}>Deposit</ActionButton>
        )}
        {payment && !payment.posted && !draft.dirty && can("accounting.delete_payment") && (
          // A draft, or a cheque held and handed back or replaced before it was deposited: nothing was posted, so it
          // goes. Without this a held cheque left the register only by being deposited.
          <ActionButton danger pending={act.pending} onClick={async () => {
            const said = await ask({ title: cheque ? "Delete the held cheque" : `Delete the draft ${config.noun}`, submit: "Delete", danger: true,
              note: cheque
                ? `Cheque ${payment.cheque_number || ""} for ${money(payment.amount)} leaves the register. Nothing was posted, so the books do not change.`
                : `Nothing was posted, so the books do not change.`, fields: [] });
            if (said === null) return;
            setDeleting(true);
            const outcome = await act.run("DELETE", `${ENDPOINT}${payment.id}/`, undefined, { done: cheque ? "Cheque deleted from the register" : "Draft deleted" });
            if (outcome.ok) navigate(config.base, { replace: true });
            else setDeleting(false);
          }}>Delete</ActionButton>
        )}
        {payment?.posted && !payment.voided && cheque && can("accounting.post_payment") && (
          <ActionButton danger pending={act.pending} onClick={async () => {
            const said = await ask({ title: "The cheque was returned unpaid", submit: "Returned unpaid", danger: true,
              note: `The ${config.field}s it paid are owed again; the bank's charges are booked from the same bank to the charges account chosen on the page.`,
              fields: [
                { key: "date", label: "Returned on", kind: "date", hint: "The day the bank returned it" },
                { key: "charges", label: "Bank charges", kind: "money" },
                { key: "memo", label: "Why", hint: "Funds insufficient, signature differs" },
              ] });
            if (said === null) return;
            const body: Record<string, unknown> = { date: said.date, charges: said.charges, memo: said.memo,
              ...(chargesAccount ? { charges_account: chargesAccount } : {}) };
            void act.run("POST", `${ENDPOINT}${payment.id}/bounce/`, body, { done: "Returned unpaid: voided and the charges booked" });
          }}>Returned unpaid</ActionButton>
        )}
        {payment?.posted && !payment.voided && (
          <>
            <a className="btn" href={`${ENDPOINT}${payment.id}/pdf/`} target="_blank" rel="noopener">{config.direction === "disbursement" ? "Remittance advice" : "Receipt"} PDF</a>
            {can("accounting.change_payment") && (
              <ActionButton pending={act.pending} onClick={() => void act.run("POST", `${ENDPOINT}${payment.id}/send/`, {}, {
                done: (reply) => `${config.direction === "disbursement" ? "Remittance advice" : "Receipt"} sent to ${(reply as unknown as { sent_to: string }).sent_to}`,
              })}>Email {config.direction === "disbursement" ? "remittance advice" : "receipt"}</ActionButton>
            )}
          </>
        )}
        {payment?.posted && !payment.voided && can("accounting.post_payment") && (
          <ActionButton danger pending={act.pending} onClick={async () => {
            // The day the bank took it back, so that month's statement reconciles.
            const said = await ask({ title: "Void the payment", submit: "Void", danger: true, fields: [
              { key: "memo", label: "Why it is void", hint: "A bounced cheque, a recalled transfer" },
              { key: "date", label: "Void on", kind: "date", hint: "The day the bank returned it" },
            ] });
            if (said) void act.run("POST", `${ENDPOINT}${payment.id}/void/`, said, { done: `Voided: the ${config.field}s it paid are owed again` });
          }}>Void</ActionButton>
        )}
      </DocHeader>
      {dialog}
      <Sheet>
        <div className="field-grid">
          {isNew && withStaff && (
            <Field label={side.party}>
              {(fid) => <select id={fid} value={toStaff ? "staff" : "trade"} onChange={(e) => {
                setToStaff(e.target.value === "staff");
                draft.set("party", null as never);
                draft.set("counterpart_account", null as never);
              }}>
                <option value="trade">{side.trade}</option>
                <option value="staff">One of the staff</option>
              </select>}
            </Field>
          )}
          {/* Saved, it may be a vendor, a customer or one of the staff: who the money went to or came from. */}
          <Field label={!isNew ? side.party : toStaff ? "Employee" : config.role === "customer" ? "Customer" : "Vendor"} errors={draft.errors.party}>
            {(fid) => !editable
              ? <output id={fid}>{payment?.party_name}</output>
              : toStaff
                ? <RecordPicker<{ id: number; code: string; name: string }> id={fid} endpoint="/api/core/parties/" fixed={STAFF}
                    value={(value.party as number | null) ?? null} onChange={(v) => draft.set("party", v as never)}
                    label={(row) => row.name} detail={(row) => row.code} placeholder="Type their name or code" invalid={!!draft.errors.party} />
                : <PartyPicker role={config.role} id={fid} value={(value.party as number | null) ?? null} invalid={!!draft.errors.party} onChange={(v) => draft.set("party", v as never)} />}
          </Field>
          {readsAccounts && (
            <Field label="Settles" errors={draft.errors.counterpart_account}
              hint={isNew ? (toStaff ? side.staffHint : side.emptyHint) : undefined}>
              {(fid) => isNew
                ? <RecordPicker<{ id: number; code: string; name: string }> id={fid} endpoint="/api/accounting/accounts/" fixed={toStaff ? SETTLES_FOR_STAFF : SETTLES}
                    value={(value.counterpart_account as number | null) ?? null} onChange={(next) => draft.set("counterpart_account", next as never)}
                    // Empty is the company's payables or receivables (Payment.save), and refused for staff: the box said
                    // "Net pay payable" while empty sent nothing, and a salary posted to trade payables under the
                    // employee's name.
                    label={(row) => `${row.code} · ${row.name}`} placeholder={toStaff ? "Choose what it settles" : side.tradeAccount}
                    invalid={!!draft.errors.counterpart_account} />
                : <output id={fid}>{String(payment?.counterpart_account_name ?? "")}</output>}
            </Field>
          )}
          <Field label={dateLabel} hint={dateHint} errors={draft.errors.payment_date}>
            {(fid, described) => editable
              ? <input id={fid} aria-describedby={described} type="date" value={String(value.payment_date ?? "")} onChange={(e) => draft.set("payment_date", e.target.value as never)} />
              : <output id={fid}>{date(payment?.payment_date)}</output>}
          </Field>
          <Field label="Amount" errors={draft.errors.amount}>
            {(fid) => editable
              ? <DecimalInput id={fid} places={2} value={String(value.amount ?? "")} onChange={(v) => draft.set("amount", v as never)} aria-invalid={!!draft.errors.amount} />
              : <output id={fid} className="figure">{money(payment?.amount)}</output>}
          </Field>
          <Field label="How" errors={draft.errors.instrument}>
            {(fid) => editable
              ? <select id={fid} value={String(value.instrument ?? "")} onChange={(e) => draft.set("instrument", e.target.value as never)}>
                  {INSTRUMENTS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              : <output id={fid}>{INSTRUMENTS.find(([key]) => key === (payment?.instrument ?? ""))?.[1]}</output>}
          </Field>
          {(value.instrument === "cheque" || cheque) && (
            <>
              <Field label="Cheque number" errors={draft.errors.cheque_number}>
                {(fid) => editable
                  ? <input id={fid} value={String(value.cheque_number ?? "")} onChange={(e) => draft.set("cheque_number", e.target.value as never)} />
                  : <output id={fid}>{payment?.cheque_number}</output>}
              </Field>
              <Field label="Date on the cheque" hint={editable ? "Dated ahead, it is held until then" : undefined} errors={draft.errors.cheque_date}>
                {(fid) => editable
                  ? <input id={fid} type="date" value={String(value.cheque_date ?? "")} onChange={(e) => draft.set("cheque_date", e.target.value as never)} />
                  : <output id={fid}>{date(payment?.cheque_date ?? "")}</output>}
              </Field>
              <Field label="Drawn on" errors={draft.errors.drawn_on}>
                {(fid) => editable
                  ? <input id={fid} value={String(value.drawn_on ?? "")} onChange={(e) => draft.set("drawn_on", e.target.value as never)} />
                  : <output id={fid}>{payment?.drawn_on || "—"}</output>}
              </Field>
              <Field label={receipt ? "Cheque in hand since" : "Cheque handed over on"} errors={draft.errors.received_on}>
                {(fid) => editable
                  ? <input id={fid} type="date" value={String(value.received_on ?? "")} onChange={(e) => draft.set("received_on", e.target.value as never)} />
                  : <output id={fid}>{date(payment?.received_on ?? "")}</output>}
              </Field>
            </>
          )}
          {payment?.posted && !payment.voided && cheque && readsAccounts && can("accounting.post_payment") && (
            <Field label="Bank charges go to" hint="If the bank returns it: the expense its charges are booked to">
              {(fid) => <RecordPicker<{ id: number; code: string; name: string }> id={fid} endpoint="/api/accounting/accounts/" fixed={EXPENSE}
                value={chargesAccount} onChange={(next) => setChargesAccount(next)}
                label={(row) => `${row.code} · ${row.name}`} placeholder="Bank charges" />}
            </Field>
          )}
          {payment?.bounced_on && (
            <Field label="Returned unpaid" hint="Voided on the day; the bank's charges booked">
              {(fid) => <output id={fid}>{date(payment.bounced_on ?? "")}{payment.bounce_charges ? `, charges ${money(payment.bounce_charges)}` : ""}</output>}
            </Field>
          )}
          <Field label="Reference" hint="Cheque or UTR number" errors={draft.errors.reference}>
            {(fid, described) => editable
              ? <input id={fid} aria-describedby={described} value={String(value.reference ?? "")} onChange={(e) => draft.set("reference", e.target.value as never)} />
              : <output id={fid}>{payment?.reference || "—"}</output>}
          </Field>
          {readsAccounts && (
            <Field label={config.direction === "receipt" ? "Into" : "From"} hint={editable ? "A bank, cash or card account. Empty: the company's bank" : undefined} errors={draft.errors.bank_account}>
              {(fid) => editable
                ? <RecordPicker<{ id: number; code: string; name: string }> id={fid} endpoint="/api/accounting/accounts/" fixed={MONEY}
                    value={(value.bank_account as number | null) ?? null} onChange={(next) => draft.set("bank_account", next as never)}
                    label={(row) => `${row.code} · ${row.name}`} placeholder="Bank, cash or card" invalid={!!draft.errors.bank_account} />
                : <output id={fid}>{payment?.bank_account_name}</output>}
            </Field>
          )}
          {payment?.posted && payment.paid_to_particulars ? (
            <Field label="Their bank account" hint="As it read when this posted">
              {(fid) => <output id={fid}>{String(payment.paid_to_particulars)}</output>}
            </Field>
          ) : null}
        </div>
        {[...(readsAccounts ? [] : ["bank_account"]), ...(readsAccounts && isNew ? [] : ["counterpart_account"]), "non_field_errors"].map((key) => draft.errors[key] && (
          <p key={key} className="form-error" role="alert">{draft.errors[key]!.join(" ")}</p>
        ))}
      </Sheet>
      {payment?.posted && !payment.voided && can(`${config.app}.view_${config.field}payment`) && can(`${config.app}.view_${config.field}`) && (
        <Apply config={config} payment={payment} highlight={Number(params.get(config.field)) || null} />
      )}
      {payment && <Trail model="accounting.payment" id={payment.id} />}
    </article>
  );
}

/** Putting a posted payment against the invoices or bills it settles. */
function Apply({ config, payment, highlight }: { config: MoneyConfig; payment: Payment; highlight: number | null }) {
  const { can } = useAccess();
  const act = useAct();
  const [appliedPage, setAppliedPage] = useState(1);
  const [openPage, setOpenPage] = useState(1);
  const appliedRows = usePage<Allocation>(config.allocations, { payment: payment.id }, appliedPage, 50);
  // Only what this money can settle: the server refuses another control
  // account or currency, so offering those would only invite a refusal.
  const openRows = usePage<OpenInvoice>(config.documents, {
    [config.role]: payment.party, open: "true", ordering: "due_date",
    [config.account]: String(payment.counterpart_account ?? ""), currency: String(payment.currency ?? ""),
  },
    openPage, 50, payment.party !== null);
  const applied = { data: appliedRows.data?.rows };
  const open = { data: openRows.data?.rows, isPending: openRows.isPending };
  const kind = config.field; // "invoice" | "bill"
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  // The server's figure: adding up the allocations on this page alone
  // read a receipt applied to 250 invoices as part applied.
  const left = payment.unallocated;
  const canApply = can(`${config.app}.add_${kind}payment`);

  return (
    <section className="sheet apply">
      <header className="apply-head">
        <h2>Applied to {kind}s</h2>
        <span className={positive(left) ? "pill pill-open" : "pill pill-done"}>{positive(left) ? `${money(left)} not yet applied` : "All applied"}</span>
      </header>
      {applied.data?.length ? (
        <><table>
          <tbody>
            {applied.data.map((row) => {
              const number = row[`${kind}_number`] ?? "";
              return (
                <tr key={row.id}>
                  <td><Link to={config.documentHref(row[kind] as number)}>{number}</Link></td>
                  <td className="k-money">{money(row.amount)}</td>
                  <td>{payment.posted && !payment.voided && positive(row.discount_earned ?? "0") && can(`${config.app}.add_${kind}payment`) && (
                    // The early-settlement discount this money earned, if it came within the days (O109).
                    <button type="button" className="btn" disabled={act.pending}
                      onClick={() => void act.run("POST", `${config.documents}${String(row[kind])}/take_settlement_discount/`,
                        { payment: payment.id }, { done: `Settlement discount taken on ${number}` })}>Take the discount ({money(row.discount_earned ?? "0")})</button>
                  )}</td>
                  <td>{can(`${config.app}.delete_${kind}payment`) && (
                    <button type="button" className="icon-btn" aria-label={`Take ${number} off this ${config.noun}`} disabled={act.pending}
                      onClick={() => void act.run("DELETE", `${config.allocations}${row.id}/`, undefined, { done: "Taken off" })}>×</button>
                  )}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {appliedRows.data && <Pager page={appliedPage} size={50} total={appliedRows.data.total} onPage={setAppliedPage} />}</>
      ) : <p className="muted">Nothing applied yet.</p>}

      {canApply && positive(left) && (
        <>
          <h3>Open {kind}s of this {config.role}</h3>
          {payment.posted && open.data?.length ? (
            // What is left applied bill by bill, oldest due first, as Tally does; none the customer disputes (g116).
            <p><button type="button" className="btn" disabled={act.pending}
              onClick={() => void act.run("POST", `${config.allocations}oldest-first/`, { payment: payment.id }, {
                done: (made) => `Applied to ${(made as unknown[]).length} ${kind}${(made as unknown[]).length === 1 ? "" : "s"}, oldest first`,
              })}>Apply oldest first</button></p>
          ) : null}
          {open.data?.length ? (
            <><table>
              <thead><tr><th scope="col">{kind === "invoice" ? "Invoice" : "Bill"}</th><th scope="col">Due</th><th scope="col" className="k-money">Owed</th><th scope="col" className="k-money">Apply</th><th /></tr></thead>
              <tbody>
                {open.data.map((invoice) => {
                  const suggested = least(invoice.amount_due, left);
                  const typed = amounts[invoice.id] ?? suggested;
                  return (
                    <tr key={invoice.id} className={invoice.id === highlight ? "highlight" : undefined}>
                      <td><Link to={config.documentHref(invoice.id)}>{invoice.number}</Link></td>
                      <td>{date(invoice.due_date)}</td>
                      <td className="k-money">{money(invoice.amount_due)}</td>
                      <td className="k-money">
                        <DecimalInput className="cell-input" places={2} aria-label={`Amount to apply to ${invoice.number}`} value={typed}
                          onChange={(v) => setAmounts({ ...amounts, [invoice.id]: v })} />
                      </td>
                      <td>
                        <button type="button" className="btn" disabled={act.pending || !positive(typed || "0")}
                          onClick={() => void act.run("POST", config.allocations, { [kind]: invoice.id, payment: payment.id, amount: typed },
                            { done: `Applied to ${invoice.number}`, onDone: () => setAmounts({}) })}>
                          Apply
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {openRows.data && <Pager page={openPage} size={50} total={openRows.data.total} onPage={setOpenPage} />}</>
          ) : <p className="muted">{open.isPending ? "…" : `Nothing is owed on posted ${kind}s.`}</p>}
        </>
      )}
    </section>
  );
}
