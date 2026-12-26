import { useRef, useState } from "react";

import { useAct, useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { RecordPicker } from "../../forms/RecordPicker";

type Due = { operation: number; step: string; check: string; state: string };
type Employee = { id: number; employee_number: string; name: string };

/**
 * A check's photo taken in the office (O818, O819), for a run its station cannot serve: two released runs on one bank
 * with no loom named, so no station can tell whose a photo is; a machine moved or taken off its station after the run
 * was released. Without it such a run owed a photo nobody could take, and was never closed. Who took it is named;
 * the server asks what a station's photo is asked (the run released, the check due, the person employed that day,
 * the file a photograph), and one taken badly is voided and taken again, as at a station. Offered on any released run
 * to whoever may add a photo check: the server asks the right, not the reason.
 */
export function PhotoTake({ run }: { run: { id: number; status: string } }) {
  const { can } = useAccess();
  const act = useAct<{ id: number }>();
  const allowed = can("manufacturing.add_photocheck") && run.status === "released";
  const due = useGet<Due[]>("/api/manufacturing/photo-checks/due/", { work_order: run.id }, allowed);
  const [chosen, setChosen] = useState("");
  const [takenBy, setTakenBy] = useState<number | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  if (!allowed) return null;
  const open = (due.data ?? []).filter((row) => row.state === "due");
  if (!open.length) return null;
  const take = async () => {
    const row = open.find((check) => `${check.operation}|${check.check}` === chosen);
    if (!row || takenBy === null || !file) return;
    const form = new FormData();
    form.append("operation", String(row.operation));
    form.append("check", row.check);
    form.append("taken_by", String(takenBy));
    form.append("photo", file);
    const outcome = await act.run("POST", "/api/manufacturing/photo-checks/take/", form, { done: "Photo kept on the run" });
    if (outcome.ok) {
      setChosen("");
      setFile(null);
      if (picker.current) picker.current.value = "";
    }
  };
  return (
    <section className="related">
      <h2 className="section-title">Take a photo check in the office</h2>
      <p className="muted">Where the station cannot take a check for this run, take it here and name who took the photo.</p>
      <div className="form-row">
        <label>Check{" "}
          <select aria-label="Check" value={chosen} onChange={(event) => setChosen(event.target.value)}>
            <option value="">Choose a check</option>
            {open.map((row) => (
              <option key={`${row.operation}|${row.check}`} value={`${row.operation}|${row.check}`}>{row.step} · {row.check}</option>
            ))}
          </select>
        </label>
        <label>Taken by{" "}
          <RecordPicker<Employee> endpoint="/api/hr/employees/" value={takenBy} onChange={(id) => setTakenBy(id)}
            label={(row) => `${row.employee_number} · ${row.name}`} ariaLabel="Taken by" />
        </label>
        <label>Photo{" "}
          <input ref={picker} type="file" aria-label="Photo" accept="image/jpeg,image/png"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <button type="button" className="btn primary" disabled={act.pending || !chosen || takenBy === null || !file}
          onClick={() => void take()}>Take</button>
      </div>
    </section>
  );
}
