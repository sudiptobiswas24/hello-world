import { useState } from "react";
import { useNavigate } from "react-router";

import { useAct } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ActionButton } from "../../forms/Document";
import { DecimalInput, Field } from "../../forms/fields";
import type { TradeLine } from "../../forms/Lines";
import { RecordPicker } from "../../forms/RecordPicker";
import { quantity } from "../../lib/format";

interface Category { id: number; code: string; name: string }

/**
 * A posted bill's line made fixed assets, one a unit (O26): a machine is neither stock nor an expense, so its cost is
 * moved off wherever the bill put it and onto the category's asset account, on the bill's date. Asked of whoever posts
 * journal entries, as the server asks. Its reverse is on the asset: "Undo the capitalisation".
 */
export function CapitaliseLine({ billId, lines }: { billId: number; lines: TradeLine[] }) {
  const { can } = useAccess();
  const navigate = useNavigate();
  const act = useAct<unknown>();
  const [open, setOpen] = useState(false);
  const blank = { line: "", category: null as number | null, name: "", in_service_date: "", life_months: "", salvage_value: "" };
  const [form, setForm] = useState(blank);
  if (!can("accounting.post_journalentry") || !can("assets.view_assetcategory")) return null;
  // A charge (freight, packing) is not a machine; whatever else the bill bought may be.
  const offered = lines.filter((line) => !line.charge);
  if (offered.length === 0) return null;
  const label = (line: TradeLine) => line.label || line.description || `Line ${line.id}`;

  const capitalise = async () => {
    const body = Object.fromEntries(Object.entries({ ...form, line: Number(form.line) })
      .filter(([, value]) => value !== "" && value !== null));
    const outcome = await act.run("POST", `/api/purchasing/bills/${billId}/capitalise/`, body, {
      done: (made) => {
        const assets = made as unknown as { id: number }[];
        return `${assets.length} fixed asset${assets.length === 1 ? "" : "s"} made`;
      },
      labels: { line: "Line", category: "Category", name: "Name", in_service_date: "In service from",
        life_months: "Life in months", salvage_value: "Salvage value" },
    });
    if (outcome.ok) {
      const assets = outcome.data as unknown as { id: number }[];
      setOpen(false);
      setForm(blank);
      if (assets.length > 0) navigate(`/accounts/assets/${assets[0]!.id}`);
    }
  };

  if (!open) {
    return (
      <div className="row-actions">
        <button type="button" className="btn" onClick={() => setOpen(true)}>Make it a fixed asset</button>
      </div>
    );
  }
  return (
    <form className="sheet action-form" aria-label="Make it a fixed asset"
      onSubmit={(event) => { event.preventDefault(); void capitalise(); }}>
      <h2>Make it a fixed asset</h2>
      <p className="muted">One asset a unit, at what the line put in its account, moved to the category's asset account on
        the bill's date. Each is a draft until it is put into service.</p>
      <div className="field-grid">
        <Field label="Line">{(id) => (
          <select id={id} value={form.line} onChange={(event) => setForm({ ...form, line: event.target.value })}>
            <option value="">Choose the line</option>
            {offered.map((line) => <option key={line.id} value={line.id}>{label(line)} ({quantity(line.quantity)})</option>)}
          </select>
        )}</Field>
        <Field label="Category">{(id) => (
          <RecordPicker<Category> id={id} ariaLabel="Category" endpoint="/api/assets/categories/" value={form.category}
            label={(row) => `${row.code} ${row.name}`} onChange={(next) => setForm({ ...form, category: next })} />
        )}</Field>
        <Field label="Name" hint="Left empty, the line's own">{(id) => (
          <input id={id} value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} />
        )}</Field>
        <Field label="In service from" hint="Left empty, set when it is put into service">{(id) => (
          <input id={id} type="date" value={form.in_service_date}
            onChange={(event) => setForm({ ...form, in_service_date: event.target.value })} />
        )}</Field>
        <Field label="Life in months" hint="Left empty, the category's">{(id) => (
          <input id={id} inputMode="numeric" value={form.life_months}
            onChange={(event) => setForm({ ...form, life_months: event.target.value })} />
        )}</Field>
        <Field label="Salvage value">{(id) => (
          <DecimalInput id={id} value={form.salvage_value} onChange={(value) => setForm({ ...form, salvage_value: value })} />
        )}</Field>
      </div>
      <div className="row-actions">
        <ActionButton primary pending={act.pending} disabled={!form.line || form.category === null}
          onClick={() => void capitalise()}>Capitalise</ActionButton>
        <button type="button" className="btn" onClick={() => setOpen(false)}>Not now</button>
      </div>
    </form>
  );
}
