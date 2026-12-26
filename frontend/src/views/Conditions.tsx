import { useState } from "react";

import { useAct } from "../api/hooks";

/** A field a condition may ask of, as the server describes it (apps/core/rules_api.py). */
export interface Asked { key: string; label: string; kind: string; choices?: [string, string][] }
export interface Condition { field: string; op: string; value?: string }

/**
 * The conditions of a rule or an approval stage: each must hold of the record as it stands. Read and changed as one
 * list, saved with a PATCH of the record's `conditions`, so the server's own check words a wrong one.
 */
export function ConditionsEditor({ path, conditions, asked, ops, editable }: {
  path: string;
  conditions: Condition[];
  asked: Asked[];
  ops: [string, string][];
  editable: boolean;
}) {
  const act = useAct();
  const [field, setField] = useState(asked[0]?.key ?? "");
  const [op, setOp] = useState("is");
  const [value, setValue] = useState("");
  const named = new Map(asked.map((one) => [one.key, one]));
  const opWords = new Map(ops);
  const chosen = named.get(field);
  const valueless = op === "empty" || op === "set";
  const save = (next: Condition[], done: string) => act.run("PATCH", path, { conditions: next }, { done });
  const add = async () => {
    const outcome = await save([...conditions, valueless ? { field, op } : { field, op, value }], "Condition added");
    if (outcome.ok) setValue("");
  };
  const shownValue = (condition: Condition) => {
    const choices = named.get(condition.field)?.choices;
    return choices?.find(([key]) => key === condition.value)?.[1] ?? condition.value ?? "";
  };
  return (
    <section className="conditions" aria-label="Conditions">
      <h2>Conditions</h2>
      {conditions.length === 0
        ? <p className="muted">None: it holds of every record.</p>
        : (
          <ul>
            {conditions.map((condition, i) => (
              <li key={`${condition.field}-${i}`}>
                <span>{named.get(condition.field)?.label ?? condition.field} {opWords.get(condition.op) ?? condition.op} {shownValue(condition)}</span>
                {editable && (
                  <button type="button" className="btn" disabled={act.pending}
                    onClick={() => void save(conditions.filter((_, j) => j !== i), "Condition taken off")}>Take off</button>
                )}
              </li>
            ))}
          </ul>
        )}
      {editable && asked.length > 0 && (
        <div className="condition-adder">
          <select aria-label="Condition field" value={field} onChange={(event) => { setField(event.target.value); setValue(""); }}>
            {asked.map((one) => <option key={one.key} value={one.key}>{one.label}</option>)}
          </select>
          <select aria-label="Compared" value={op} onChange={(event) => setOp(event.target.value)}>
            {ops.map(([key, words]) => <option key={key} value={key}>{words}</option>)}
          </select>
          {!valueless && (chosen?.choices
            ? (
              <select aria-label="Condition value" value={value} onChange={(event) => setValue(event.target.value)}>
                <option value="">Choose…</option>
                {chosen.choices.map(([key, words]) => <option key={key} value={key}>{words}</option>)}
              </select>
            )
            : chosen?.kind === "bool"
              ? (
                <select aria-label="Condition value" value={value} onChange={(event) => setValue(event.target.value)}>
                  <option value="">Choose…</option><option value="true">Yes</option><option value="false">No</option>
                </select>
              )
              : <input aria-label="Condition value" type={chosen?.kind === "date" ? "date" : "text"}
                inputMode={chosen?.kind === "number" ? "decimal" : undefined}
                value={value} onChange={(event) => setValue(event.target.value)} />)}
          <button type="button" className="btn" disabled={act.pending || !field || (!valueless && value === "")}
            onClick={() => void add()}>Add the condition</button>
        </div>
      )}
    </section>
  );
}
