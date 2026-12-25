import { Link, useNavigate } from "react-router";

import { useAct, useGet } from "../../api/hooks";
import { useAccess } from "../../auth/me";
import { ActionButton } from "../../forms/Document";
import { date } from "../../lib/format";
import { ErrorPanel } from "../../shell/ErrorPanel";
import { DataTable, type Column } from "../../views/DataTable";

interface Short {
  rule: number; item: string; warehouse: string; on_hand: string; on_order: string; requisitioned: string;
  committed: string; projected: string; minimum: string; target: string; shortfall: string; suggested: string;
  vendor: string; requested_by: string; [key: string]: unknown;
}

interface Asked {
  id: number; requisition: number; number: string; status: string; request_date: string; requested_by: string;
  item: string; warehouse: string; quantity: string; unit: string; still_asked: string; [key: string]: unknown;
}

const REPORTS = "/api/purchasing/purchasing-reports/";

/** The item opens its rule for whoever may read rules: a Purchase Manager reads this screen and not them. */
const shortColumns = (readsRules: boolean): Column<Short>[] => [
  { key: "item", label: "Item",
    render: (row) => (readsRules ? <Link to={`/purchasing/reorder-rules/${row.rule}`}>{row.item}</Link> : row.item) },
  { key: "warehouse", label: "At", width: "8rem" },
  { key: "on_hand", label: "On hand", kind: "quantity", width: "7rem" },
  { key: "on_order", label: "On order", kind: "quantity", width: "7rem" },
  { key: "requisitioned", label: "Asked for", kind: "quantity", width: "7rem" },
  { key: "committed", label: "To ship", kind: "quantity", width: "7rem" },
  { key: "projected", label: "Projected", kind: "quantity", width: "7rem" },
  { key: "minimum", label: "Minimum", kind: "quantity", width: "7rem" },
  { key: "suggested", label: "Order", kind: "quantity", width: "7rem" },
  { key: "vendor", label: "Vendor", width: "10rem" },
  { key: "requested_by", label: "Asked by", width: "10rem",
    render: (row) => row.requested_by || <span className="muted">Nobody: the night raises nothing for it</span> },
];

const ASKED: Column<Asked>[] = [
  { key: "number", label: "Requisition", width: "10rem",
    render: (row) => <Link to={`/purchasing/requisitions/${row.requisition}`}>{row.number || "Draft"}</Link> },
  { key: "status", label: "State", width: "7rem" },
  { key: "request_date", label: "Raised", width: "8rem", render: (row) => date(row.request_date) },
  { key: "requested_by", label: "Asked by", width: "10rem" },
  { key: "item", label: "Item" },
  { key: "warehouse", label: "At", width: "8rem" },
  { key: "quantity", label: "Asked", kind: "quantity", width: "7rem" },
  { key: "still_asked", label: "Not yet ordered", kind: "quantity", width: "8rem" },
];

/**
 * What has fallen to its reorder point once what is on order, what is already asked for and what is still to ship
 * are counted, how much to order to reach the target, and who asks for it. Each night the rules draft a requisition
 * for it from that person (manage.py reorder_nightly); what they have asked for and no confirmed order has taken over
 * yet is listed below, so the same need is never asked for twice. Raising it by hand asks as you.
 */
export default function Reorder() {
  const { can } = useAccess();
  const navigate = useNavigate();
  const act = useAct<{ id: number; requisition: string }>();
  const short = useGet<Short[]>(`${REPORTS}reorder/`);
  const readsRequisitions = can("purchasing.view_purchaserequisition");
  const asked = useGet<Asked[]>(`${REPORTS}reorder-raised/`, undefined, readsRequisitions);
  const raise = () => void act.run("POST", `${REPORTS}raise-reorder-requisition/`, {}, {
    done: "Requisition drafted",
    onDone: (made) => navigate(`/purchasing/requisitions/${made.id}`),
  });
  return (
    <section className="report">
      <header className="list-head">
        <h1>What to reorder</h1>
        {can("purchasing.add_purchaserequisition") && (short.data?.length ?? 0) > 0 && (
          <ActionButton primary pending={act.pending} onClick={raise}>Raise a requisition</ActionButton>
        )}
      </header>
      {short.isError ? <ErrorPanel error={short.error} retry={() => void short.refetch()} /> : (
        <DataTable<Short> rows={short.data ?? []} columns={shortColumns(can("purchasing.view_reorderrule"))}
          pending={short.isPending}
          caption="Under its reorder point"
          empty="Nothing is under its reorder point, net of what is on order and asked for." />
      )}
      {readsRequisitions && (
        <section aria-label="Asked for by the rules">
          <h2>Asked for by the rules, not yet on a confirmed order</h2>
          {asked.isError ? <ErrorPanel error={asked.error} retry={() => void asked.refetch()} /> : (
            <DataTable<Asked> rows={asked.data ?? []} columns={ASKED} pending={asked.isPending}
              empty="The rules have asked for nothing that is still waiting." />
          )}
        </section>
      )}
    </section>
  );
}
