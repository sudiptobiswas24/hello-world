import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { list } from "../api/client";
import { useAct } from "../api/hooks";
import { useAccess } from "../auth/me";
import { count, dateTime } from "../lib/format";
import { ErrorPanel } from "../shell/ErrorPanel";

interface Logo { id: number; name: string; width: number; height: number; uploaded_at: string; uploaded_by: string }
interface Company { id: number; name: string; legal_name: string; logo: Logo | null }

const COMPANY = "/api/core/company/";

/**
 * The company's logo, uploaded once and drawn at the head of every PDF the system prints, beside the name, address
 * and GSTIN (apps/core/company_logo.py, apps/core/documents.py). A sample page shows the head as every document
 * prints it. Another upload replaces it; taking it off prints without one. Whoever keeps the company does it;
 * anyone who reads the company sees it.
 */
export default function Letterhead() {
  const { can } = useAccess();
  const act = useAct<unknown>();
  const file = useRef<HTMLInputElement>(null);
  const [chosen, setChosen] = useState<File | null>(null);
  const company = useQuery({
    queryKey: ["list", COMPANY, { page_size: 1 }],
    queryFn: async ({ signal }) => (await list<Company>(COMPANY, { page_size: 1 }, signal)).rows[0] ?? null,
  });
  const keeps = can("core.change_company");
  if (company.isError) return <ErrorPanel error={company.error} retry={() => void company.refetch()} />;
  if (company.isPending) return <div className="loading">…</div>;
  const row = company.data;
  if (!row) return <div className="empty"><p>The company is not set up yet: Settings, Company.</p></div>;
  const logo = row.logo;
  const upload = async () => {
    if (!chosen) return;
    const form = new FormData();
    form.append("logo", chosen);
    const outcome = await act.run("POST", `${COMPANY}${row.id}/logo/`, form, { done: "Logo kept: every document prints it" });
    if (outcome.ok) {
      setChosen(null);
      if (file.current) file.current.value = "";
    }
  };
  const takeOff = () => {
    if (!window.confirm("Print every document without a logo from now on? The logo stays on file for what printed it.")) return;
    void act.run("DELETE", `${COMPANY}${row.id}/logo/`, undefined, { done: "Logo taken off" });
  };
  return (
    <section className="letterhead-screen">
      <header className="list-head">
        <h1>Logo and letterhead</h1>
        <a className="btn" href={`${COMPANY}${row.id}/letterhead-sample/`} target="_blank" rel="noopener">Print a sample page</a>
      </header>
      <div className="letterhead-preview" aria-label="The head of every printed page">
        {logo
          ? <img src={`${COMPANY}${row.id}/logo/?v=${logo.id}`} alt={`${row.name}'s logo`} />
          : <p className="muted">No logo: documents print the letterhead alone.</p>}
        <div>
          <strong>{row.name}</strong>
          {row.legal_name && row.legal_name !== row.name && <div>{row.legal_name}</div>}
          <small className="muted">Beside it every page prints the address and the GSTIN, as each document is issued.</small>
        </div>
      </div>
      {logo && (
        <p className="logo-facts">
          {logo.name || "The logo"}: {count(logo.width)} × {count(logo.height)} pixels, uploaded {dateTime(logo.uploaded_at)}
          {logo.uploaded_by ? ` by ${logo.uploaded_by}` : ""}.
        </p>
      )}
      {keeps && (
        <form className="logo-upload" onSubmit={(event) => { event.preventDefault(); void upload(); }}>
          <label>
            <span>{logo ? "Another logo" : "Logo"}: a PNG or JPEG picture, up to 1 MB</span>
            <input ref={file} type="file" accept="image/png,image/jpeg" aria-label="Logo picture"
              onChange={(event) => setChosen(event.target.files?.[0] ?? null)} />
          </label>
          <button type="submit" className="btn primary" disabled={!chosen || act.pending}>Upload</button>
          {logo && <button type="button" className="btn danger" disabled={act.pending} onClick={takeOff}>Take the logo off</button>}
        </form>
      )}
    </section>
  );
}
