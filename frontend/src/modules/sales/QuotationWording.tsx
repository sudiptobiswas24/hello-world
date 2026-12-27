import { useState } from "react";

import { useAct, useRows } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ActionButton } from "../../forms/Document";

interface Text { id: number; kind: string; text: string; position: number }
interface Template { id: number; name: string }

const KINDS: [string, string][] = [["section", "Section heading"], ["note", "Note"]];

/**
 * A quotation's section headings and notes, each printed before the priced line in its place, and the templates
 * that add a usual offer's rows at once. Written while the quotation is a draft; what it added is removed the same
 * way (L13, w2-sal).
 */
export function QuotationWording({ quotation, editable }: { quotation: number; editable: boolean }) {
  const { can } = useAccess();
  const act = useAct();
  // Asked only of whoever may read them: the AR Manager reads quotations and not their wording, and was refused
  // on every quotation opened (the browser sweep).
  const mayRead = can("sales.view_quotationtext");
  const texts = useRows<Text>("/api/sales/quotation-texts/", { quotation: String(quotation) }, mayRead);
  const templates = useRows<Template>("/api/sales/quotation-templates/", { is_active: "true" },
    editable && can("sales.view_quotationtemplate"));
  const [kind, setKind] = useState("section");
  const [text, setText] = useState("");
  const [position, setPosition] = useState("1");
  const [template, setTemplate] = useState("");
  const writing = editable && can("sales.add_quotationtext");
  const rows = texts.data ?? [];

  const add = async () => {
    const outcome = await act.run("POST", "/api/sales/quotation-texts/", { quotation, kind, text, position },
      { done: kind === "section" ? "Heading added" : "Note added" });
    if (outcome.ok) setText("");
  };

  if (!mayRead) return null;
  return (
    <section className="related-list" aria-label="Sections and notes">
      <h2>Sections and notes</h2>
      {rows.length === 0 ? <p className="muted">None: the priced lines print on their own.</p> : (
        <table>
          <thead><tr><th>Before line</th><th>Kind</th><th>Reads</th>{editable && <th />}</tr></thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>{row.position}</td>
                <td>{KINDS.find(([key]) => key === row.kind)?.[1] ?? row.kind}</td>
                <td>{row.text}</td>
                {editable && (
                  <td>
                    {can("sales.delete_quotationtext") && (
                      <ActionButton pending={act.pending} onClick={() => void act.run("DELETE", `/api/sales/quotation-texts/${row.id}/`, undefined, { done: "Removed" })}>
                        Remove
                      </ActionButton>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {writing && (
        <form className="field-grid" aria-label="Add a heading or a note" onSubmit={(event) => { event.preventDefault(); void add(); }}>
          <label>Kind
            <select aria-label="Kind" value={kind} onChange={(event) => setKind(event.target.value)}>
              {KINDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label>Reads <input aria-label="Reads" value={text} onChange={(event) => setText(event.target.value)} /></label>
          <label>Before line <input aria-label="Before line" type="number" min={1} value={position} onChange={(event) => setPosition(event.target.value)} /></label>
          <ActionButton pending={act.pending} onClick={() => void add()}>Add</ActionButton>
        </form>
      )}
      {editable && can("sales.change_quotation") && (templates.data?.length ?? 0) > 0 && (
        <form className="field-grid" aria-label="Apply a template" onSubmit={(event) => event.preventDefault()}>
          <label>Template
            <select aria-label="Template" value={template} onChange={(event) => setTemplate(event.target.value)}>
              <option value="">—</option>
              {templates.data!.map((row) => <option key={row.id} value={String(row.id)}>{row.name}</option>)}
            </select>
          </label>
          <ActionButton pending={act.pending} disabled={!template}
            onClick={() => void act.run("POST", `/api/sales/quotations/${quotation}/apply_template/`, { template: Number(template) },
              { done: "Template applied" })}>
            Apply template
          </ActionButton>
        </form>
      )}
    </section>
  );
}
