import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError, get, send, toldAs, type Query } from "../api/client";
import { count, date, money, quantity } from "../lib/format";
import { ErrorPanel } from "../shell/ErrorPanel";
import { useToast } from "../shell/Toasts";
import type {
  ArtworkVersion, Complaint, Delivery, Invoice, Order, StatementData, SummaryData, Tender,
} from "./types";

// Every address the portal asks, each its own party's records only (apps/portal/api.py). Declared here, beside the
// writes that use them, so the gate's screenkeys reads what each write sends.
export const SUMMARY = "/api/portal/summary/";
const ORDERS = "/api/portal/orders/";
const SAMPLES = "/api/portal/samples/";
const DELIVERIES = "/api/portal/deliveries/";
const INVOICES = "/api/portal/invoices/";
const STATEMENT = "/api/portal/statement/";
const COMPLAINTS = "/api/portal/complaints/";
const ARTWORK = "/api/portal/artwork/";
const TENDERS = "/api/portal/tenders/";

/** One read of the portal's API, kept by its address (and what it asks), so an answer refreshes every read of it. */
function useRead<T>(path: string, query?: Query) {
  return useQuery({ queryKey: [path, query ?? {}], queryFn: ({ signal }) => get<T>(path, query, signal) });
}

/** A list's latest 500: the server pages at 50 unless asked (apps.core.api.HeaderPagination). */
const LATEST: Query = { page_size: 500 };

/** A read drawn: its rows once they are here, or why they are not. */
function Shown<T>({ read, children }: { read: ReturnType<typeof useRead<T>>; children: (data: T) => ReactNode }) {
  if (read.error) return <ErrorPanel error={read.error} retry={() => void read.refetch()} />;
  if (!read.data) return <p className="loading">Opening...</p>;
  return <>{children(read.data)}</>;
}

function Paper({ href, children }: { href: string; children: ReactNode }) {
  // A PDF the server makes for this person only; opened by the browser, which sends the session with it.
  return <a className="btn small" href={href} target="_blank" rel="noopener">{children}</a>;
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

/**
 * An action that changes something on the server, and the toast that says how it went. `after` runs the moment it
 * is done, before the reads are asked again: what it clears is clear before the page shows the new state, so nothing
 * typed once that state shows is cleared under the person's hands.
 */
function useAnswer<T>(run: (body: T) => Promise<unknown>, done: string, refresh: string[], after?: () => void) {
  const client = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: run,
    onSuccess: async () => {
      after?.();
      toast.ok(done);
      await Promise.all(refresh.map((key) => client.invalidateQueries({ queryKey: [key] })));
    },
    onError: (error) => toast.bad(error instanceof ApiError ? toldAs(error) : String(error)),
  });
}

// -- your account ---------------------------------------------------------------------------------------------------

export function Summary() {
  const read = useRead<SummaryData>(SUMMARY);
  return (
    <Shown read={read}>
      {(summary) => (
        <>
          <h2>Your account</h2>
          <div className="tiles">
            <Link className="tile link" to="/statement" aria-label="Amount due">
              <span>Amount due</span>
              <strong data-testid="amount-due">{money(summary.amount_due)}</strong>
              <small>{summary.base_currency}</small>
            </Link>
            {summary.overdue.map((owed) => (
              <Link key={owed.currency} className="tile link" to={`/statement?currency=${owed.currency}`}
                aria-label={`Overdue in ${owed.currency}`}>
                <span>Overdue</span>
                <strong data-testid="overdue">{money(owed.amount)}</strong>
                <small>{owed.currency}</small>
              </Link>
            ))}
            <Link className="tile link" to="/orders" aria-label="Open orders">
              <span>Open orders</span>
              <strong>{count(summary.open_orders)}</strong>
            </Link>
            <Link className="tile link" to="/complaints" aria-label="Open complaints">
              <span>Open complaints</span>
              <strong>{count(summary.open_complaints)}</strong>
            </Link>
            <Link className="tile link" to="/artwork" aria-label="Artwork waiting for your answer">
              <span>Artwork waiting for your answer</span>
              <strong data-testid="artwork-waiting">{count(summary.artwork_waiting)}</strong>
            </Link>
          </div>
          <p className="muted">Signed in as {summary.name} ({summary.email}) for {summary.party}.</p>
        </>
      )}
    </Shown>
  );
}

// -- orders and samples ---------------------------------------------------------------------------------------------

function OrderTable({ rows, base, sample }: { rows: Order[]; base: string; sample?: boolean }) {
  return (
    <div className="card table-wrap">
      <table>
        <thead>
          <tr>
            <th>Order</th><th>Date</th><th>Your reference</th>{sample && <th>Sample</th>}<th>Status</th>
            <th className="num">Total</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td><Link to={`/${base}/${row.id}`}>{row.number}</Link></td>
              <td>{date(row.order_date)}</td>
              <td>{row.reference}</td>
              {sample && <td>{row.sample_label}</td>}
              <td>{row.status_label}</td>
              <td className="num">{row.currency} {money(row.total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Orders() {
  const read = useRead<Order[]>(ORDERS, LATEST);
  return (
    <>
      <h2>Orders</h2>
      <Shown read={read}>
        {(rows) => (rows.length ? <OrderTable rows={rows} base="orders" /> : <Empty>No orders yet.</Empty>)}
      </Shown>
    </>
  );
}

export function Samples() {
  const read = useRead<Order[]>(SAMPLES, LATEST);
  return (
    <>
      <h2>Samples</h2>
      <Shown read={read}>
        {(rows) => (rows.length ? <OrderTable rows={rows} base="samples" sample /> : <Empty>No samples sent to you.</Empty>)}
      </Shown>
    </>
  );
}

export function OrderPage({ kind }: { kind: "orders" | "samples" }) {
  const { id } = useParams();
  const path = `${kind === "orders" ? ORDERS : SAMPLES}${id}/`;
  const read = useRead<Order>(path);
  return (
    <Shown read={read}>
      {(order) => (
        <>
          <h2>{kind === "orders" ? "Order" : "Sample"} {order.number}</h2>
          <div className="card">
            <p>
              {date(order.order_date)} · {order.status_label}
              {order.reference && <> · Your reference {order.reference}</>}
              {order.sample && <> · {order.sample_label} sample</>}
            </p>
            {order.papers.length > 0 && (
              <div className="papers">
                {order.papers.includes("acknowledgement") && <Paper href={`${path}pdf/`}>Order acknowledgement (PDF)</Paper>}
                {kind === "orders" && order.papers.includes("proforma") && <Paper href={`${path}pdf/?kind=proforma`}>Proforma invoice (PDF)</Paper>}
              </div>
            )}
          </div>
          <div className="card table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Item</th><th className="num">Ordered</th><th className="num">Rate</th><th className="num">Amount</th>
                  <th className="num">Sent</th><th className="num">To come</th>
                </tr>
              </thead>
              <tbody>
                {order.lines.map((line, index) => (
                  <tr key={index}>
                    <td>{line.item && <strong>{line.item} </strong>}{line.name}</td>
                    <td className="num">{line.quantity === null ? "" : `${quantity(line.quantity)} ${line.uom}`}</td>
                    <td className="num">{line.unit_price === null ? "" : money(line.unit_price)}</td>
                    <td className="num">{money(line.amount)}</td>
                    <td className="num" data-testid="sent">{line.shipped === null ? "" : quantity(line.shipped)}</td>
                    <td className="num" data-testid="to-come">{line.to_come === null ? "" : quantity(line.to_come)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr><td colSpan={3}>Before tax</td><td className="num">{money(order.subtotal)}</td><td colSpan={2} /></tr>
                <tr><td colSpan={3}>Tax</td><td className="num">{money(order.tax)}</td><td colSpan={2} /></tr>
                <tr>
                  <th colSpan={3}>Total</th>
                  <th className="num" data-testid="order-total">{order.currency} {money(order.total)}</th>
                  <td colSpan={2} />
                </tr>
              </tfoot>
            </table>
          </div>
          {(order.deliveries.length > 0 || order.invoices.length > 0) && (
            <div className="card">
              {order.deliveries.length > 0 && (
                <p>
                  Deliveries:{" "}
                  {order.deliveries.map((row) => (
                    <Link key={row.id} to={`/deliveries/${row.id}`}>{row.number}{row.is_return ? " (return)" : ""} </Link>
                  ))}
                </p>
              )}
              {order.invoices.length > 0 && (
                <p>Invoices: {order.invoices.map((row) => <Link key={row.id} to="/invoices">{row.number} </Link>)}</p>
              )}
            </div>
          )}
        </>
      )}
    </Shown>
  );
}

// -- deliveries -----------------------------------------------------------------------------------------------------

export function Deliveries() {
  const read = useRead<Delivery[]>(DELIVERIES, LATEST);
  return (
    <>
      <h2>Deliveries</h2>
      <Shown read={read}>
        {(rows) => rows.length ? (
          <div className="card table-wrap">
            <table>
              <thead><tr><th>Challan</th><th>Date</th><th>Order</th><th>Lorry receipt</th><th>Vehicle</th><th>Invoice</th></tr></thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td><Link to={`/deliveries/${row.id}`}>{row.number}</Link>{row.is_return && " (returned to us)"}</td>
                    <td>{date(row.delivery_date)}</td>
                    <td>{row.order}</td>
                    <td>{row.lr_number}{row.lr_date && ` of ${date(row.lr_date)}`}</td>
                    <td>{row.vehicle_number}</td>
                    <td>{row.invoice_number}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty>Nothing has been sent to you yet.</Empty>}
      </Shown>
    </>
  );
}

export function DeliveryPage() {
  const { id } = useParams();
  const path = `${DELIVERIES}${id}/`;
  const read = useRead<Delivery>(path);
  return (
    <Shown read={read}>
      {(delivery) => (
        <>
          <h2>{delivery.is_return ? "Return" : "Delivery"} {delivery.number}</h2>
          <div className="card">
            <p>
              {date(delivery.delivery_date)} · Order {delivery.order}
              {delivery.returns && <> · Returns {delivery.returns}</>}
              {delivery.lr_number && <> · Lorry receipt {delivery.lr_number}</>}
              {delivery.received_on && <> · Received on {date(delivery.received_on)} by {delivery.received_by}</>}
            </p>
            <div className="papers"><Paper href={`${path}pdf/`}>Delivery challan (PDF)</Paper></div>
          </div>
          <div className="card table-wrap">
            <table>
              <thead><tr><th>Item</th><th className="num">Quantity</th><th>Batches</th></tr></thead>
              <tbody>
                {delivery.lines.map((line, index) => (
                  <tr key={index}>
                    <td>{line.item && <strong>{line.item} </strong>}{line.name}</td>
                    <td className="num">{quantity(line.quantity)} {line.uom}</td>
                    <td data-testid="batches">{line.lots.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Shown>
  );
}

// -- invoices and the statement -------------------------------------------------------------------------------------

export function Invoices() {
  const read = useRead<Invoice[]>(INVOICES, LATEST);
  return (
    <>
      <h2>Invoices</h2>
      <Shown read={read}>
        {(rows) => rows.length ? (
          <div className="card table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Number</th><th>Kind</th><th>Date</th><th>Due</th><th className="num">Total</th>
                  <th className="num">Left to pay</th><th />
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id} data-testid={`invoice-${row.number}`}>
                    <td>{row.number}</td>
                    <td>{row.kind}{row.against && ` on ${row.against}`}</td>
                    <td>{date(row.invoice_date)}</td>
                    <td>{date(row.due_date)} {row.overdue && <span className="pill pill-warn">Overdue</span>}</td>
                    <td className="num">{row.currency} {money(row.total)}</td>
                    <td className="num">{money(row.amount_due)}</td>
                    <td><Paper href={`${INVOICES}${row.id}/pdf/`}>PDF</Paper></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty>No invoices yet.</Empty>}
      </Shown>
    </>
  );
}

/** A figure that is nought, read off its text (never turned into a float). */
function nothing(value: string): boolean {
  return /^-?0*(\.0*)?$/.test(value);
}

export function Statement() {
  const [since, setSince] = useState("");
  const [asOf, setAsOf] = useState("");
  // An account in more than one currency is read one currency at a time; the Overdue tile of each sends it here.
  const [searchParams] = useSearchParams();
  const [currency, setCurrency] = useState(searchParams.get("currency") ?? "");
  const query = new URLSearchParams();
  if (currency) query.set("currency", currency);
  if (since) query.set("since", since);
  if (asOf) query.set("as_of", asOf);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const read = useRead<StatementData>(STATEMENT, { currency: currency || undefined, since: since || undefined, as_of: asOf || undefined });
  const currencies = read.data?.currencies ?? [];
  return (
    <>
      <h2>Statement of account</h2>
      <div className="card papers">
        {currencies.length > 1 && (
          <label className="field">Currency{" "}
            <select value={currency || read.data?.currency || ""} onChange={(event) => setCurrency(event.target.value)}>
              {currencies.map((code) => <option key={code} value={code}>{code}</option>)}
            </select>
          </label>
        )}
        <label className="field">From <input type="date" value={since} onChange={(event) => setSince(event.target.value)} /></label>
        <label className="field">To <input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} /></label>
        <Paper href={`${STATEMENT}pdf/${suffix}`}>Statement (PDF)</Paper>
      </div>
      <Shown read={read}>
        {(statement) => (
          <div className="card table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Date</th><th>What</th><th>Reference</th><th>Details</th><th className="num">Debit</th>
                  <th className="num">Credit</th><th className="num">Balance</th>
                </tr>
              </thead>
              <tbody>
                <tr><td colSpan={6}>Brought forward</td><td className="num">{money(statement.opening_balance)}</td></tr>
                {statement.entries.map((row, index) => (
                  <tr key={index}>
                    <td>{date(row.date)}</td><td>{row.kind}</td><td>{row.reference}</td><td>{row.description}</td>
                    <td className="num">{nothing(row.debit) ? "" : money(row.debit)}</td>
                    <td className="num">{nothing(row.credit) ? "" : money(row.credit)}</td>
                    <td className="num">{money(row.balance)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th colSpan={6}>Owed on {date(statement.as_of)} ({statement.currency})</th>
                  <th className="num" data-testid="closing-balance">{money(statement.closing_balance)}</th>
                </tr>
                <tr><td colSpan={6}>Of which overdue</td><td className="num">{money(statement.overdue)}</td></tr>
              </tfoot>
            </table>
          </div>
        )}
      </Shown>
    </>
  );
}

// -- complaints -----------------------------------------------------------------------------------------------------

function Reopen({ complaint }: { complaint: Complaint }) {
  const [reason, setReason] = useState("");
  const [open, setOpen] = useState(false);
  const answer = useAnswer(
    (body: { reason: string }) => send("POST", `${COMPLAINTS}${complaint.id}/reopen/`, { reason: body.reason }),
    `${complaint.number} is open again.`, [COMPLAINTS, SUMMARY],
  );
  if (!open) return <button type="button" className="btn small" onClick={() => setOpen(true)}>Reopen</button>;
  return (
    <form className="answer" onSubmit={(event) => { event.preventDefault(); answer.mutate({ reason }); }}>
      <label className="field">What is still wrong <input value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      <div className="papers">
        <button type="submit" className="btn small primary" disabled={answer.isPending}>Reopen {complaint.number}</button>
        <button type="button" className="btn small ghost" onClick={() => setOpen(false)}>Keep it closed</button>
      </div>
    </form>
  );
}

export function Complaints() {
  const read = useRead<Complaint[]>(COMPLAINTS, LATEST);
  return (
    <>
      <div className="papers"><h2>Complaints</h2><Link className="btn small primary" to="/complaints/raise">Raise a complaint</Link></div>
      <Shown read={read}>
        {(rows) => rows.length ? (
          <div className="card table-wrap">
            <table>
              <thead><tr><th>Number</th><th>Received</th><th>About</th><th>Batches</th><th>Where it stands</th><th /></tr></thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id} data-testid={`complaint-${row.number}`}>
                    <td>{row.number}</td>
                    <td>{date(row.received_on)}</td>
                    <td>{row.category_label}: {row.description}</td>
                    <td>{row.batches.join(", ")}</td>
                    <td>
                      {row.status_label}
                      {row.root_cause && <><br />Cause found: {row.root_cause}</>}
                      {row.rejection_reason && <><br />Not upheld: {row.rejection_reason}</>}
                      {row.reopened_reason && row.status === "open" && <><br />Reopened: {row.reopened_reason}</>}
                    </td>
                    <td>{row.status !== "open" && <Reopen complaint={row} />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty>No complaints raised.</Empty>}
      </Shown>
    </>
  );
}

export function RaiseComplaint() {
  const summary = useRead<SummaryData>(SUMMARY);
  const navigate = useNavigate();
  const [category, setCategory] = useState("");
  const [description, setDescription] = useState("");
  const [affected, setAffected] = useState("");
  const [batches, setBatches] = useState("");
  const answer = useAnswer(
    (body: { category: string; description: string; quantity_affected: string | null; lots: string[] }) =>
      send<Complaint>("POST", COMPLAINTS, {
        category: body.category, description: body.description, quantity_affected: body.quantity_affected, lots: body.lots,
      }),
    "Your complaint is raised: the plant's quality team has been told.", [COMPLAINTS, SUMMARY],
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const lots = batches.split(/[\s,]+/).map((code) => code.trim()).filter(Boolean);
    answer.mutate(
      { category, description, quantity_affected: affected.trim() || null, lots },
      { onSuccess: () => void navigate("/complaints") },
    );
  };
  const fields = answer.error instanceof ApiError ? answer.error.fields : {};
  return (
    <Shown read={summary}>
      {(data) => (
        <form className="card answer" onSubmit={submit}>
          <h2>Raise a complaint</h2>
          <label className="field">What is wrong
            <select value={category} onChange={(event) => setCategory(event.target.value)}>
              <option value="">Choose...</option>
              {data.complaint_categories.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {fields.category && <p className="field-error">{fields.category.join(" ")}</p>}
          <label className="field">Tell us what you found
            <textarea rows={4} value={description} onChange={(event) => setDescription(event.target.value)} />
          </label>
          {fields.description && <p className="field-error">{fields.description.join(" ")}</p>}
          <label className="field">How many are affected
            <input inputMode="decimal" value={affected} onChange={(event) => setAffected(event.target.value)} />
          </label>
          {fields.quantity_affected && <p className="field-error">{fields.quantity_affected.join(" ")}</p>}
          <label className="field">Batch codes from the bags' labels, if you have them
            <input value={batches} onChange={(event) => setBatches(event.target.value)} placeholder="LOT-1234, LOT-1235" />
          </label>
          {fields.lots && <p className="field-error">{fields.lots.join(" ")}</p>}
          <div className="papers">
            <button type="submit" className="btn primary" disabled={answer.isPending}>Raise the complaint</button>
            <Link className="btn ghost" to="/complaints">Back</Link>
          </div>
        </form>
      )}
    </Shown>
  );
}

// -- artwork --------------------------------------------------------------------------------------------------------

function Decide({ version }: { version: ArtworkVersion }) {
  const [note, setNote] = useState("");
  const refresh = [ARTWORK, SUMMARY];
  // Each answer starts from an empty note: the reason given for taking an answer back is not a rejection's note.
  const cleared = () => setNote("");
  const approve = useAnswer((body: { note: string }) => send("POST", `${ARTWORK}${version.id}/approve/`, { note: body.note }),
    `Version ${version.number} of ${version.title} is approved.`, refresh, cleared);
  const reject = useAnswer((body: { note: string }) => send("POST", `${ARTWORK}${version.id}/reject/`, { note: body.note }),
    `Version ${version.number} of ${version.title} is rejected: the plant has been told what to change.`, refresh,
    cleared);
  const withdraw = useAnswer((body: { note: string }) => send("POST", `${ARTWORK}${version.id}/withdraw/`, { note: body.note }),
    `Your answer on version ${version.number} is taken back.`, refresh, cleared);
  const busy = approve.isPending || reject.isPending || withdraw.isPending;
  if (!version.is_latest) return null;
  if (version.status === "sent") {
    return (
      <div className="answer">
        <label className="field">Your note (what to change, if you reject it)
          <textarea rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        <div className="papers">
          <button type="button" className="btn primary" disabled={busy} onClick={() => approve.mutate({ note })}>Approve</button>
          <button type="button" className="btn danger" disabled={busy} onClick={() => reject.mutate({ note })}>Reject</button>
        </div>
      </div>
    );
  }
  return (
    <div className="answer">
      <label className="field">Why you take your answer back
        <input value={note} onChange={(event) => setNote(event.target.value)} />
      </label>
      <div className="papers">
        <button type="button" className="btn" disabled={busy} onClick={() => withdraw.mutate({ note })}>Take my answer back</button>
      </div>
    </div>
  );
}

export function Artwork() {
  const read = useRead<ArtworkVersion[]>(ARTWORK, LATEST);
  return (
    <>
      <h2>Artwork sent to you</h2>
      <Shown read={read}>
        {(rows) => rows.length ? rows.map((version) => (
          <section key={version.id} className="card version" data-testid={`artwork-${version.id}`}>
            <h3>{version.title}: version {version.number}</h3>
            <p>
              {version.item} {version.item_name} · Sent {date(version.sent_on)} ·{" "}
              <strong data-testid="artwork-status">{version.status_label}</strong>
              {version.decided_by && <> by {version.decided_by} on {date(version.decided_on)}</>}
              {!version.is_latest && " · a later version has been sent"}
            </p>
            {version.changes && <p>What changed: {version.changes}</p>}
            {version.decision_note && <p>Note: {version.decision_note}</p>}
            {version.files.length > 0 && (
              <div className="papers">
                {version.files.map((file) => (
                  <a key={file.id} className="btn small" href={`${ARTWORK}${version.id}/files/${file.id}/`}>{file.name}</a>
                ))}
              </div>
            )}
            <Decide version={version} />
          </section>
        )) : <Empty>No artwork has been sent to you.</Empty>}
      </Shown>
    </>
  );
}

// -- tenders --------------------------------------------------------------------------------------------------------

export function Tenders() {
  const read = useRead<Tender[]>(TENDERS, LATEST);
  return (
    <>
      <h2>Tenders</h2>
      <Shown read={read}>
        {(rows) => rows.length ? (
          <div className="card table-wrap">
            <table>
              <thead><tr><th>Your reference</th><th>Title</th><th>Due</th><th>Where it stands</th><th className="num">Our bid</th><th>Order</th></tr></thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td>{row.reference}</td>
                    <td>{row.title}</td>
                    <td>{date(row.due_on)}</td>
                    <td>{row.status_label}{row.submitted_on && ` (submitted ${date(row.submitted_on)})`}</td>
                    <td className="num">{row.our_bid === null ? "" : money(row.our_bid)}</td>
                    <td>{row.order}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty>No tenders.</Empty>}
      </Shown>
    </>
  );
}
