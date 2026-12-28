import { useState } from "react";

import { useGet } from "../../api/hooks";
import { date } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { DataTable } from "../../views/DataTable";

interface Row { id: number; code: string; name: string; machine_code: string; vendor_name: string; warranty_until: string;
  warranty_days_left: number; warranty_terms: string; [key: string]: unknown }

/** Equipment whose warranty ends soon, soonest first: what to have the vendor look at while it still pays. */
export default function WarrantiesEnding() {
  const [within, setWithin] = useState("30");
  const rows = useGet<Row[]>("/api/manufacturing/equipment/warranties-ending/", { within });
  if (rows.isError) return <ErrorPanel error={rows.error} retry={() => void rows.refetch()} />;
  return (
    <section className="report">
      <header className="list-head">
        <h1>Warranties ending</h1>
        <label>Within days <input type="number" min={1} value={within} onChange={(event) => setWithin(event.target.value)} /></label>
      </header>
      <DataTable<Row>
        rows={rows.data ?? []}
        pending={rows.isPending}
        empty="No warranty ends in that time."
        href={(row) => `/plant/equipment/${row.id}`}
        columns={[
          { key: "code", label: "Tag", width: "8rem" },
          { key: "name", label: "What" },
          { key: "machine_code", label: "Machine", width: "7rem" },
          { key: "vendor_name", label: "Call", width: "12rem" },
          { key: "warranty_terms", label: "Covers" },
          { key: "warranty_until", label: "Last day", width: "9rem", render: (row) => date(row.warranty_until) },
          { key: "warranty_days_left", label: "Days left", width: "7rem", kind: "quantity" },
        ]}
      />
    </section>
  );
}
