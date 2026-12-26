import { Link } from "react-router";

import { dateTime } from "../../lib/format";
import { RecordScreen } from "../../views/RecordScreen";

/**
 * One photo taken for a step's check (L11), at a station or in the office for a run its station cannot serve (O818),
 * shown as taken. Never edited: one taken badly is voided, saying why, while its run is open, and taken again.
 */
export default function PhotoCheckForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/photo-checks/"
      back="/production/photo-checks"
      backLabel="Photo checks"
      newTitle="Photo check"
      heading={(row) => `${String(row.run)} · ${String(row.check_name)}`}
      state={(row) => (row.state === "void" ? { label: "Void", tone: "void" } : { label: "Standing", tone: "good" })}
      permissions={{}}
      fields={[
        { key: "run", label: "Run", readOnly: true,
          show: (row) => <Link to={`/production/work-orders/${String(row.work_order)}`}>{String(row.run)}</Link> },
        { key: "step", label: "Step", readOnly: true },
        { key: "check_name", label: "Check", readOnly: true },
        { key: "taken_by_name", label: "Taken by", readOnly: true },
        { key: "taken_at", label: "Taken at", readOnly: true, show: (row) => dateTime(row.taken_at as string) },
        { key: "machine_code", label: "On", readOnly: true,
          show: (row) => `${String(row.machine_code || "—")}${row.station_code ? ` at ${String(row.station_code)}` : " · taken in the office"}` },
        { key: "void_reason", label: "Why void", readOnly: true, show: (row) => String(row.void_reason || "—") },
      ]}
      below={(row) => (
        <figure className="sheet">
          <img src={`/api/manufacturing/photo-checks/${String(row.id)}/photo/`} alt={`${String(row.check_name)} on ${String(row.run)}`}
            style={{ maxWidth: "100%", maxHeight: "32rem" }} />
          <figcaption className="muted">{String(row.step)} · {String(row.check_name)}</figcaption>
        </figure>
      )}
      actions={[
        { label: "Void", path: "void", permission: "manufacturing.change_photocheck", danger: true,
          when: (row) => row.state === "standing", done: "Voided: take it again at the station or on the run",
          fields: [{ key: "reason", label: "Why", kind: "text" }] },
      ]}
    />
  );
}
