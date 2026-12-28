import { useQueries, useQuery } from "@tanstack/react-query";
import { SmartButtons, type SmartDef } from "./SmartButtons";
import { Trail, useKindOf } from "./Trail";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { get, list, type Query } from "../api/client";
import { useAct, useGet, useRecord } from "../api/hooks";
import { FormLabels } from "../api/labels";
import { useAccess } from "../auth/me";
import { ActionButton, DocHeader, Sheet } from "../forms/Document";
import { DecimalInput, Field, today } from "../forms/fields";
import { RecordPicker } from "../forms/RecordPicker";
import { useDraft } from "../forms/useDraft";
import { clock, date, money, quantity } from "../lib/format";
import { ErrorPanel } from "../shell/ErrorPanel";
import { ExtraFields } from "../forms/ExtraFields";
import { DataTable, type Column } from "./DataTable";
import { t } from "../lib/i18n";

type Row = Record<string, unknown> & { id: number };
/** What an action form's fields hold, by key: what a declared body is given to build what it sends. */
export type Values = Record<string, unknown>;

export type FieldKind =
  | "text" | "textarea" | "decimal" | "money" | "integer" | "date" | "time" | "bool" | "choice" | "ref" | "refs" | "pick";

/**
 * One box on a record. `ref` is a short master read whole (machines, work
 * centres, shifts) and shown by name; `pick` is a long one searched as
 * typed (items, parties, employees).
 */
export interface FieldDef {
  key: string;
  label: string;
  kind?: FieldKind;
  hint?: string;
  choices?: [string, string][];
  ref?: { endpoint: string; label: (row: Row) => string; query?: Query; permission?: string };
  pick?: { endpoint: string; label: (row: Row) => string; detail?: (row: Row) => string; query?: Query; permission?: string };
  /** Decimal places a decimal box takes. */
  places?: number;
  /** A decimal that may be less than nothing (a write-off). */
  negative?: boolean;
  /** Shown, never sent: the server works it out. */
  readOnly?: boolean;
  /** Set when the record is made and fixed after; or fixed after for the records this says (a draft capitalised from its bill). */
  createOnly?: boolean | ((record: Row) => boolean);
  /** Changed even where the screen's `editable` says the record is not: a computed plan's certificate (O433). */
  evenWhenFixed?: boolean;
  /** Left out of the new form. */
  existingOnly?: boolean;
  /** Asked only when the record is made, and not shown after (it was turned into something else). */
  newOnly?: boolean;
  wide?: boolean;
  /** What a new record starts with. */
  initial?: unknown;
  /** What it starts with once its `ref` list has been read, where that decides it: the default receiving warehouse. */
  initialFrom?: (refs: Row[]) => unknown;
  /** How it reads when it cannot be changed, if not the plain value. */
  show?: (record: Row) => ReactNode;
}

/**
 * Something done to the record that is not an edit: complete a job, void
 * a reading. Its own fields are asked in a small form under the header.
 */
export interface ActionDef {
  label: string;
  /** The action's path under the record: "complete" posts to {id}/complete/. */
  path: string;
  permission: string;
  when?: (record: Row) => boolean;
  /** Or worked out from the record: a statement's match offers its own lines. */
  fields?: FieldDef[] | ((record: Row) => FieldDef[]);
  /** Said when it is done; or worked out from the answer (a posting's warning). */
  done: string | ((result: Row) => string);
  primary?: boolean;
  danger?: boolean;
  /** Where it posts, when not under the record (a repair raised on a stoppage). */
  url?: (record: Row) => string;
  /** What it sends, when not its fields as they are. Given its fields' values and nothing else (Values). */
  body?: (values: Values, record: Row) => unknown;
  /** Where to go after, given what the server answered. */
  then?: (result: Row) => string;
}

/** A page a record opens in a new tab, served by the API under the record's own read permission. */
export interface LinkDef {
  label: string;
  href: (record: Row) => string;
  when?: (record: Row) => boolean;
  /** Another screen of the application, opened here; otherwise a file (a PDF) in a new tab. */
  same?: boolean;
}

/** Something done to one row of a panel: return these spares. */
export interface RowAction {
  label: string;
  permission: string;
  url: (row: Row, record: Row) => string;
  when?: (row: Row) => boolean;
  done: string;
  /** Asked first, in words, when the action cannot be taken back. */
  confirm?: string;
  /** A change to the row itself (archive it) rather than an action posted to it. */
  method?: "POST" | "PATCH";
  body?: (row: Row) => unknown;
}

/** The rows that hang off the record: a job's labour, a meter's readings. */
export interface PanelDef {
  title: string;
  permission: string;
  endpoint: string;
  query: (record: Row) => Query;
  columns: Column<Row>[];
  href?: (row: Row) => string;
  /** Rows straight off the record itself, not another endpoint. */
  rows?: (record: Row) => Row[];
  /** Rows out of a report about the record, at a path naming it: a batch's trace. */
  read?: { path: (record: Row) => string; rows: (data: unknown) => Row[] };
  rowAction?: RowAction;
  /** Several, where a row can be made primary, archived or restored. */
  rowActions?: RowAction[];
  /** A line added from the panel, while the record allows it. */
  adder?: {
    label: string;
    permission: string;
    url: (record: Row) => string;
    /** Or worked out from the record: a reading's choices are its own plan's lines. */
    fields: FieldDef[] | ((record: Row) => FieldDef[]);
    body: (values: Values, record: Row) => unknown;
    when?: (record: Row) => boolean;
  };
  /**
   * A line taken off, while the record allows it. `refused` is why the server would not take this line off, in its
   * own words, or "" where it would: the line then shows why in place of the button (O570).
   */
  remover?: { permission: string; url: (row: Row) => string; when?: (record: Row) => boolean; refused?: (row: Row) => string };
}

export interface RecordScreenProps {
  endpoint: string;
  back: string;
  backLabel: string;
  /** "New maintenance schedule" */
  newTitle: string;
  heading: (record: Row) => string;
  state?: (record: Row) => { label: string; tone: string } | null;
  /**
   * Or worked out from what the form holds now: an account's parent is
   * offered from accounts of the kind chosen. Only what a box offers may
   * follow it; the boxes, their kinds and what a new record starts with
   * may not.
   */
  fields: FieldDef[] | ((value: Row) => FieldDef[]);
  actions?: ActionDef[];
  /** Pages the record opens in a new tab: its PDF, a printed card. */
  links?: LinkDef[];
  /** The record's kind as app.model, for its trail; read off its endpoint when not given. */
  trail?: string;
  panels?: PanelDef[];
  permissions: { add?: string; change?: string; delete?: string };
  /** Whether the record may still be edited in its present state. */
  editable?: (record: Row) => boolean;
  /**
   * Whether the record may still be deleted, where that is not the same as editable: a confirmed bank rate is
   * corrected, not removed (O556). The server's own rule, read off the record, so Delete is offered only where
   * the server would take it.
   */
  deletable?: (record: Row) => boolean;
  /** Where to go after a create (default: the new record). A delete always goes back to the list. */
  afterCreate?: (record: Row) => string;
  /** Where a new one is posted, when an action makes it rather than the collection. */
  createUrl?: string;
  note?: (record: Row | undefined) => ReactNode;
  /** Below the panels: an editor the record shares with a document (its trade lines). */
  below?: (record: Row, editable: boolean) => ReactNode;
  /** The kind of record for the keeper's custom fields ("inventory.item"), shown after its own. */
  extras?: string;
  /** Counts of what the record has led to, under its header, each opening its list. */
  smart?: (record: Row) => SmartDef[];
}

/**
 * A record's own date, which starts at today as an order's does (O407): 83 of 144 New forms opened with every date
 * blank, an adjustment's and a count's own among them. Not a window (valid from, to), a due date, or a "done on",
 * where blank means "not yet". Named one by one, because a day wrongly started at today is kept without a word (a
 * "returned on" would say it came back), where one left out is only asked for. One the server fills itself when it
 * is not sent (a packaging movement's, a gate pass's) is filled there even when it is not named here: a new record
 * sends nothing for what was left empty (bodyFor).
 */
const OWN_DATE = new Set([
  "date", "adjustment_date", "count_date", "transfer_date", "receipt_date", "delivery_date", "bill_date",
  "invoice_date", "payment_date", "order_date", "request_date", "issue_date", "shift_date", "loss_date",
  "received_on", "spent_on", "reported_on", "inspected_on", "worked_on", "visit_date", "claim_date",
  "indent_date", "moved_on",
]);

/**
 * What a new record starts as. A field the server sets (readOnly) is left out, unless it says what it starts at
 * (`initial`): then it is shown with that value and never sent (O588: a new lead read "New", not nothing).
 */
export function blank(fields: FieldDef[]): Row {
  const row: Row = { id: 0 };
  for (const field of fields) {
    if (field.existingOnly) continue;
    if (field.readOnly) {
      if (field.initial !== undefined) row[field.key] = field.initial;
      continue;
    }
    row[field.key] = field.initial !== undefined ? field.initial
      : field.kind === "bool" ? false
      : field.kind === "date" && field.initial === undefined ? (OWN_DATE.has(field.key) ? today() : null)
      // A time left alone is no time, not "" (hr1): DRF reads "" as a time written wrongly, so a day with no punch and
      // an accident nobody stopped work for could not be entered.
      : field.kind === "ref" || field.kind === "pick" || field.kind === "decimal" || field.kind === "money" || field.kind === "integer"
        || field.kind === "time" ? null
      : field.kind === "refs" ? []
      : field.kind === "choice" ? field.choices?.[0]?.[0] ?? ""
      : "";
  }
  return row;
}

/** Whether a new record's sheet shows a field: not one for saved records only, nor one the server sets unless it says what it starts at. */
export function onNewSheet(field: FieldDef): boolean {
  return !field.existingOnly && !(field.readOnly && field.initial === undefined);
}

/**
 * What a save sends: the fields a person fills in from `source`, never one the server sets or a saved record's own.
 * A new record leaves out a box that started empty and was left empty, so the server's own start applies (inv6,
 * gst6): a packaging movement the server dates today, and a cess opening it starts at 0, were refused "may not be
 * null" for the null sent. Where the server has none, it asks for the field in words. A box that started with a
 * figure (`initial`, or an own date at today) and was cleared is sent empty, so the server refuses it in words rather
 * than putting its own default back without a word: a bill of entry's surcharge cleared for an exempt consignment was
 * saved at the model's 10%. So is a box that started empty and was typed in and cleared (`touched`, the draft's): it
 * was not left alone, and a surcharge typed and then rubbed out was saved at the model's 10% without a word too.
 */
export function bodyFor(fields: FieldDef[], source: Record<string, unknown>, isNew: boolean,
  touched: ReadonlySet<string> = new Set()): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  const start: Record<string, unknown> = isNew ? blank(fields) : {};
  for (const field of fields) {
    if (field.readOnly || (isNew && field.existingOnly)) continue;
    if (isNew && source[field.key] === null && (start[field.key] ?? null) === null && !touched.has(field.key)) continue;
    if (field.key in source) body[field.key] = source[field.key];
  }
  return body;
}

/** Each box's name on the form, by the key the server answers under, for what a refusal's toast says. */
export function labelsOf(fields: FieldDef[]): Record<string, string> {
  return Object.fromEntries(fields.map((field) => [field.key, field.label]));
}

/** A record's value as words, when it cannot be changed. */
export function shown(field: FieldDef, record: Row, refs: Row[] | undefined): ReactNode {
  if (field.show) return field.show(record);
  const value = record[field.key];
  if (value === null || value === undefined || value === "") return "—";
  switch (field.kind) {
    case "money": return money(value as string);
    case "decimal": return quantity(value as string, field.places ?? 4);
    case "date": return date(value as string);
    case "time": return clock(value);
    case "bool": return value ? t("Yes") : t("No");
    case "choice": return field.choices?.find(([key]) => key === value)?.[1] ?? String(value);
    case "ref": {
      const row = refs?.find((r) => r.id === value);
      return row && field.ref ? field.ref.label(row) : `#${String(value)}`;
    }
    case "refs": {
      const ids = (value as number[]) ?? [];
      if (!ids.length) return "—";
      if (!refs) return "…";
      return ids.map((one) => { const row = refs.find((r) => r.id === one); return row && field.ref ? field.ref.label(row) : `#${one}`; }).join(", ");
    }
    case "pick": return field.pick ? <Picked field={field} record={record} /> : `#${String(value)}`;
    default: return String(value);
  }
}

/** What the server sends beside a chosen record's id to name it (`held_in_name`, `item_label`), if anything. */
export function nameBeside(record: Row, key: string): string | null {
  for (const suffix of ["_name", "_label", "_display"]) {
    const said = record[`${key}${suffix}`];
    if (typeof said === "string" && said) return said;
  }
  return null;
}

/**
 * A chosen record, named, where it cannot be changed (inv5, gst7, acct3, hr5): an approved indent read 'Charged to
 * 32', a prepaid 'Waits in 70', a saved allowance 'Employee 9'. Named as its picker names it, so a field reads the
 * same once it is fixed: read once as the picker reads it (the same cache) by whoever is known to be allowed to read the list.
 * The name the server sends beside the id stood in for that and lost the code: an approved indent's 'Charged to' read
 * 'Repairs and maintenance' where the draft's picker said '5400 · Repairs and maintenance'. That name is shown while
 * the read is out, and to whoever may not read the list; a pick that names no permission is read only where no name
 * is sent beside it, since a read the reader may not make is refused. Only a reader with neither sees the number.
 */
export function Picked({ field, record }: { field: FieldDef; record: Row }) {
  const { can } = useAccess();
  const value = record[field.key];
  const beside = nameBeside(record, field.key);
  const pick = field.pick!;
  const reads = pick.permission ? can(pick.permission) : beside === null;
  const read = useQuery({
    queryKey: ["record", pick.endpoint, String(value)],
    queryFn: ({ signal }) => get<Row>(`${pick.endpoint}${String(value)}/`, undefined, signal),
    enabled: reads,
    staleTime: 60_000,
    retry: false,
  });
  if (read.data) return <>{pick.label(read.data)}</>;
  if (beside !== null) return <>{beside}</>;
  return <>{reads && read.isPending ? "…" : `#${String(value)}`}</>;
}

/**
 * One box, editable. `refs` is the short master already read for a `ref`. `describedBy` is the id Field gives the
 * refusal or hint under the box, so a screen reader reads "This cannot be left empty." with the box's name, not the
 * name alone.
 */
export function Input({ field, value, set, id, refs, invalid, describedBy }: {
  field: FieldDef; value: unknown; set: (next: unknown) => void; id: string; refs?: Row[]; invalid?: boolean;
  describedBy?: string;
}) {
  const tied = { id, "aria-describedby": describedBy, "aria-invalid": invalid || undefined };
  switch (field.kind) {
    case "textarea":
      return <textarea {...tied} rows={3} value={String(value ?? "")} onChange={(e) => set(e.target.value)} />;
    case "decimal":
    case "money":
    case "integer":
      return (
        <DecimalInput {...tied} places={field.kind === "integer" ? 0 : field.places ?? (field.kind === "money" ? 2 : 4)}
          allowNegative={field.negative}
          value={value === null || value === undefined ? "" : String(value)}
          onChange={(next) => set(next === "" ? null : next)} />
      );
    case "date":
      return <input {...tied} type="date" value={String(value ?? "")} onChange={(e) => set(e.target.value || null)} />;
    case "time":
      return <input {...tied} type="time" value={clock(value)} onChange={(e) => set(e.target.value || null)} />;
    case "bool":
      return <input {...tied} type="checkbox" checked={Boolean(value)} onChange={(e) => set(e.target.checked)} />;
    case "choice":
      return (
        <select {...tied} value={String(value ?? "")} onChange={(e) => set(e.target.value)}>
          {field.choices?.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      );
    case "ref":
      return (
        <select {...tied} value={value === null || value === undefined ? "" : String(value)}
          onChange={(e) => set(e.target.value ? Number(e.target.value) : null)}>
          <option value="">—</option>
          {(refs ?? []).map((row) => <option key={row.id} value={row.id}>{field.ref!.label(row)}</option>)}
        </select>
      );
    case "refs": {
      // Several of a short master, each a box to tick: an item's default taxes (O395).
      const chosen = new Set((value as number[] | null) ?? []);
      return (
        <fieldset id={id} className="check-list" aria-label={field.label} aria-describedby={describedBy}>
          {(refs ?? []).map((row) => (
            <label key={row.id}>
              <input type="checkbox" checked={chosen.has(row.id as number)}
                onChange={(e) => {
                  const next = new Set(chosen);
                  if (e.target.checked) next.add(row.id as number); else next.delete(row.id as number);
                  set([...next]);
                }} />
              {field.ref!.label(row)}
            </label>
          ))}
          {refs && refs.length === 0 && <span className="muted">{t("None to choose.")}</span>}
        </fieldset>
      );
    }
    case "pick":
      return (
        <RecordPicker<Row> id={id} endpoint={field.pick!.endpoint} value={(value as number | null) ?? null}
          onChange={(next) => set(next)} label={field.pick!.label} detail={field.pick!.detail}
          fixed={field.pick!.query} invalid={invalid} ariaLabel={field.label} describedBy={describedBy} />
      );
    default:
      return <input {...tied} value={String(value ?? "")} autoComplete="off" onChange={(e) => set(e.target.value)} />;
  }
}

/**
 * The short masters a set of fields reads whole, each asked only of
 * someone who may read it.
 */
export function useRefs(fields: FieldDef[]): Record<string, Row[] | undefined> {
  const { can } = useAccess();
  const wanted = fields.filter((field) => (field.kind === "ref" || field.kind === "refs") && field.ref);
  const reads = useQueries({
    queries: wanted.map((field) => ({
      queryKey: ["reference", field.ref!.endpoint, field.ref!.query],
      queryFn: async ({ signal }: { signal: AbortSignal }) =>
        (await list<Row>(field.ref!.endpoint, { page_size: 500, ...field.ref!.query }, signal)).rows,
      staleTime: 10 * 60_000,
      enabled: !field.ref!.permission || can(field.ref!.permission),
    })),
  });
  const out: Record<string, Row[] | undefined> = {};
  wanted.forEach((field, index) => { out[field.key] = reads[index]?.data; });
  return out;
}

/** The small form an action asks before it runs. */
function ActionForm({ action, record, endpoint, onClose }: {
  action: ActionDef; record: Row; endpoint: string; onClose: () => void;
}) {
  const fields = (typeof action.fields === "function" ? action.fields(record) : action.fields) ?? [];
  const refs = useRefs(fields);
  const [values, setValues] = useState<Row>(() => {
    const start = blank(fields);
    for (const field of fields) if (field.kind === "date" && field.initial === undefined) start[field.key] = today();
    return start;
  });
  // A default the master list decides, filled once the list has come and only where nothing was chosen yet.
  const loaded = fields.filter((field) => field.initialFrom && refs[field.key]).map((field) => field.key).join(",");
  useEffect(() => {
    setValues((current) => {
      let next = current;
      for (const field of fields) {
        const rows = refs[field.key];
        if (!field.initialFrom || !rows || (current[field.key] !== null && current[field.key] !== undefined)) continue;
        const value = field.initialFrom(rows);
        if (value !== null && value !== undefined) next = { ...next, [field.key]: value };
      }
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const act = useAct<Row>();
  const navigate = useNavigate();
  const run = async () => {
    // The fields' values and nothing else: the form's own state starts as blank()'s { id: 0 }, and an action that
    // names the keys it takes (O579) refused the `id` an adder sent with it, so no count line, role or quote
    // could be added from its panel.
    const plain: Values = {};
    for (const field of fields) plain[field.key] = values[field.key];
    const body = action.body ? action.body(plain, record) : plain;
    const url = action.url ? action.url(record) : `${endpoint}${record.id}/${action.path}/`;
    const outcome = await act.run("POST", url, body, { done: action.done, labels: labelsOf(fields) });
    if (outcome.ok) {
      onClose();
      if (action.then) navigate(action.then(outcome.data));
    } else setErrors(outcome.error.fields);
  };
  return (
    <form className="sheet action-form" aria-label={action.label} onSubmit={(event) => { event.preventDefault(); void run(); }}>
      <h2>{action.label}</h2>
      <div className="field-grid">
        {fields.map((field) => (
          <Field key={field.key} label={field.label} hint={field.hint} errors={errors[field.key]} wide={field.wide}>
            {(id, describedBy) => <Input field={field} id={id} describedBy={describedBy} value={values[field.key]}
              refs={refs[field.key]} invalid={Boolean(errors[field.key])}
              set={(next) => setValues((current) => ({ ...current, [field.key]: next }))} />}
          </Field>
        ))}
      </div>
      {errors.non_field_errors && <p className="form-error" role="alert">{errors.non_field_errors.join(" ")}</p>}
      <div className="row-actions">
        <button type="submit" className={`btn${action.danger ? " danger" : " primary"}`} disabled={act.pending}>{action.label}</button>
        <button type="button" className="btn" onClick={onClose}>{t("Not now")}</button>
      </div>
    </form>
  );
}

/**
 * One master record or simple document: read, made, changed, and the
 * actions its state allows. Only what the person changed is sent, and
 * what the server refuses is shown beside the box it is about.
 */
function ReadTable({ read, record, columns, href }: {
  read: NonNullable<PanelDef["read"]>; record: Row; columns: Column<Row>[]; href?: (row: Row) => string;
}) {
  const found = useGet<unknown>(read.path(record));
  if (found.isError) return <p className="muted">Could not read it: {found.error.message}</p>;
  return <DataTable rows={found.data === undefined ? [] : read.rows(found.data)} pending={found.isPending}
    columns={columns} href={href} empty={t("None.")} />;
}

export function RecordScreen(props: RecordScreenProps) {
  const { endpoint, back, backLabel, newTitle, heading, state, fields: declared, actions = [], links = [], trail, panels = [], permissions, editable, deletable, afterCreate, note, below, createUrl, extras, smart } = props;
  const { id } = useParams();
  const isNew = id === "new";
  const navigate = useNavigate();
  const { can } = useAccess();
  const record = useRecord<Row>(endpoint, id);
  const saved = record.data;
  // Every record screen carries its trail: named by the screen when it says, else by its address.
  const kind = useKindOf(endpoint);
  const model = trail ?? kind;
  const fieldsFor = (value: Row) => (typeof declared === "function" ? declared(value) : declared);
  const draft = useDraft<Row>(isNew ? blank(fieldsFor({ id: 0 })) : saved);
  const fields = fieldsFor(draft.value);
  const refs = useRefs(fields);
  const act = useAct<Row>();
  const [asking, setAsking] = useState<ActionDef | null>(null);

  if (!isNew && record.isError) return <ErrorPanel error={record.error} retry={() => void record.refetch()} />;
  if (!isNew && !saved) return <div className="loading">{t("Opening…")}</div>;

  const mayEdit = isNew ? Boolean(permissions.add && can(permissions.add))
    : Boolean(permissions.change && can(permissions.change)) && (!editable || editable(saved!));
  // Someone who may read the list but not add to it was shown an empty record that could not be filled, and no
  // word why (O408): a store keeper's "Vehicle in".
  if (isNew && !mayEdit) {
    return (
      <div className="error-panel" role="alert">
        <h2>{t("Not allowed")}</h2>
        <p>{t("Your roles do not include making one of these. Whoever keeps them can, or an administrator can add the role to your login.")}</p>
        <p><Link to={back}>{t("Back to the list")}</Link></p>
      </div>
    );
  }
  const value = draft.value;
  // A picker reads its list; whoever may not read it sees the value, not a box.
  const mayChange = Boolean(permissions.change && can(permissions.change));
  const open = (field: FieldDef) =>
    (mayEdit || (!isNew && mayChange && Boolean(field.evenWhenFixed))) && !field.readOnly && !(!isNew && (typeof field.createOnly === "function" ? field.createOnly(saved!) : field.createOnly))
    && !(field.pick?.permission && !can(field.pick.permission));
  const anyOpen = mayEdit || fields.some(open);

  // The record's boxes, named as the sheet names them, for every refusal's toast on the screen: this screen's own
  // actions (an "Out on foot" refused about the repair warehouse said "Repair warehouse:" where the box says "Out for
  // repair at"), and its panels, lines and action forms through FormLabels.
  const labels = labelsOf(fields);
  const save = async () => {
    const source = isNew ? value : draft.changes;
    const body = bodyFor(fields, source, isNew, draft.touched);
    if (extras && "extra" in source) body.extra = source.extra;
    const outcome = isNew
      ? await act.run("POST", createUrl ?? endpoint, body, { done: t("Saved"), labels })
      : await act.run("PATCH", `${endpoint}${saved!.id}/`, body, { done: t("Saved"), labels });
    if (outcome.ok) {
      draft.reset();
      if (isNew) navigate(afterCreate ? afterCreate(outcome.data) : `${back}/${outcome.data.id}`, { replace: true });
    } else draft.failed(outcome.error);
  };
  const remove = async () => {
    if (!window.confirm("Delete this for good?")) return;
    await act.run("DELETE", `${endpoint}${saved!.id}/`, undefined,
      { done: t("Deleted"), away: () => navigate(back, { replace: true }) });
  };
  const status = saved && state ? state(saved) : null;
  const offered = saved ? actions.filter((a) => can(a.permission) && (!a.when || a.when(saved))) : [];

  return (
    <FormLabels.Provider value={labels}>
    <article className="doc">
      <DocHeader back={back} backLabel={backLabel} title={newTitle}
        number={saved ? heading(saved) : undefined} state={status?.label} tone={status?.tone}>
        {anyOpen && (isNew || draft.dirty) && (
          <ActionButton primary pending={act.pending} onClick={() => void save()}>{isNew ? t("Create") : t("Save")}</ActionButton>
        )}
        {offered.map((action) => (
          <ActionButton key={action.path} primary={action.primary} danger={action.danger} pending={act.pending}
            onClick={() => (typeof action.fields === "function" || action.fields?.length ? setAsking(action) : void act.run(
              "POST", action.url ? action.url(saved!) : `${endpoint}${saved!.id}/${action.path}/`,
              action.body ? action.body({}, saved!) : {},
              { done: action.done, labels, onDone: (result) => { if (action.then) navigate(action.then(result)); } }))}>
            {action.label}
          </ActionButton>
        ))}
        {saved && links.filter((link) => !link.when || link.when(saved)).map((link) => link.same
          ? <Link key={link.label} className="btn" to={link.href(saved)}>{link.label}</Link>
          : <a key={link.label} className="btn" href={link.href(saved)} target="_blank" rel="noopener">{link.label}</a>)}
        {saved && permissions.delete && can(permissions.delete) && (!editable || editable(saved)) && (!deletable || deletable(saved)) && (
          <ActionButton danger pending={act.pending} onClick={() => void remove()}>{t("Delete")}</ActionButton>
        )}
      </DocHeader>
      {saved && smart && <SmartButtons buttons={smart(saved)} />}
      {note?.(saved)}
      {asking && saved && (
        <ActionForm action={asking} record={saved} endpoint={endpoint} onClose={() => setAsking(null)} />
      )}
      <Sheet>
        <div className="field-grid">
          {fields.filter((field) => !(isNew && !onNewSheet(field)) && !(!isNew && field.newOnly)).map((field) => (
            <Field key={field.key} label={field.label} hint={open(field) ? field.hint : undefined}
              errors={draft.errors[field.key]} wide={field.wide || field.kind === "textarea"}>
              {(fid, described) => open(field)
                ? <Input field={field} id={fid} describedBy={described} value={value[field.key]} refs={refs[field.key]}
                    invalid={Boolean(draft.errors[field.key])}
                    set={(next) => draft.set(field.key, next as never)} />
                : <output id={fid} aria-describedby={described}>{shown(field, (saved ?? value) as Row, refs[field.key])}</output>}
            </Field>
          ))}
        </div>
        {extras && (
          <ExtraFields kind={extras} value={value.extra as Record<string, unknown> | undefined} set={(next) => draft.set("extra", next as never)}
            errors={draft.errors} editable={mayEdit} />
        )}
        {draft.errors.non_field_errors && <p className="form-error" role="alert">{draft.errors.non_field_errors.join(" ")}</p>}
      </Sheet>
      {saved && panels.map((panel) => <RecordPanel key={panel.title} panel={panel} record={saved} />)}
      {saved && below?.(saved, Boolean(permissions.change && can(permissions.change)) && (!editable || editable(saved)))}
      {saved && model && <Trail model={model} id={saved.id} />}
    </article>
    </FormLabels.Provider>
  );
}

/** Rows that hang off a record, on a record screen or any page about one (a party's addresses). */
export function RecordPanel({ panel, record }: { panel: PanelDef; record: Row }) {
  const { can } = useAccess();
  const act = useAct<Row>();
  const [adding, setAdding] = useState(false);
  if (!can(panel.permission)) return null;
  const rowActions = [...(panel.rowAction ? [panel.rowAction] : []), ...(panel.rowActions ?? [])]
    .filter((action) => can(action.permission));
  const remover = panel.remover && can(panel.remover.permission) && (!panel.remover.when || panel.remover.when(record))
    ? panel.remover : null;
  const adder = panel.adder && can(panel.adder.permission) && (!panel.adder.when || panel.adder.when(record))
    ? panel.adder : null;
  const extra: Column<Row>[] = [];
  if (rowActions.length) {
    extra.push({
      key: "_act", label: "", width: rowActions.length > 1 ? "14rem" : "8rem",
      render: (row) => (
        <span className="row-actions">
          {rowActions.filter((action) => !action.when || action.when(row)).map((action) => (
            <button key={action.label} type="button" className="btn" disabled={act.pending} onClick={() => {
              if (action.confirm && !window.confirm(action.confirm)) return;
              void act.run(action.method ?? "POST", action.url(row, record), action.body ? action.body(row) : {},
                { done: action.done });
            }}>{action.label}</button>
          ))}
        </span>
      ),
    });
  }
  if (remover) {
    extra.push({
      key: "_remove", label: "", width: remover.refused ? "18rem" : "3rem",
      render: (row) => {
        const why = remover.refused ? remover.refused(row) : "";
        return why
          ? <span className="muted">{why}</span>
          : <button type="button" className="icon-btn" aria-label={t("Remove the line")} disabled={act.pending}
              onClick={() => void act.run("DELETE", remover.url(row), undefined, { done: t("Removed") })}>×</button>;
      },
    });
  }
  const columns = [...panel.columns, ...extra];
  return (
    <section className="related">
      <h2 className="section-title">{panel.title}</h2>
      {panel.rows
        ? <DataTable rows={panel.rows(record)} columns={columns} href={panel.href} empty={t("None yet.")} />
        : panel.read
          ? <ReadTable read={panel.read} record={record} columns={columns} href={panel.href} />
          : <DataTable endpoint={panel.endpoint} query={panel.query(record)} columns={columns} href={panel.href} empty={t("None yet.")} />}
      {adder && (adding
        ? <ActionForm record={record} endpoint="" onClose={() => setAdding(false)} action={{
            label: adder.label, path: "", permission: adder.permission, done: t("Added"),
            fields: typeof adder.fields === "function" ? adder.fields(record) : adder.fields,
            url: adder.url, body: adder.body,
          }} />
        : <button type="button" className="btn" onClick={() => setAdding(true)}>{adder.label}</button>)}
    </section>
  );
}
