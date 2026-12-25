import { dateTime } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Request {
  id: number; raised_at: string; machine_code: string; fault: string; raised_by_name: string; station_code: string;
  machine_stopped: boolean; state: string; state_label: string; [key: string]: unknown;
}

const columns: Column<Request>[] = [
  { key: "raised_at", label: "Reported", sort: "raised_at", width: "11rem", render: (row) => dateTime(row.raised_at) },
  { key: "machine_code", label: "Machine", width: "7rem" },
  { key: "fault", label: "What is wrong" },
  { key: "machine_stopped", label: "Stopped", width: "6rem", render: (row) => (row.machine_stopped ? "Stopped" : "") },
  { key: "raised_by_name", label: "Reported by", width: "13rem" },
  { key: "station_code", label: "At", width: "6rem" },
  { key: "state_label", label: "State", width: "8rem" },
];

/** Faults the floor reported (L11), newest first: taken up as a job, declined, or withdrawn when raised by mistake. */
export default function MaintenanceRequests() {
  return (
    <ListView<Request>
      title="Faults reported"
      noun={["fault report", "fault reports"]}
      endpoint="/api/manufacturing/maintenance-requests/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/plant/faults/${row.id}`}
      searchHint="Fault, machine or who reported it"
      facets={[
        { label: "Nobody has acted", params: { job__isnull: "true", declined_at__isnull: "true", withdrawn_at__isnull: "true" } },
        { label: "Machine stopped", params: { machine_stopped: "true", withdrawn_at__isnull: "true" } },
      ]}
      create={{ href: "/plant/faults/new", permission: "manufacturing.add_maintenancerequest" }}
    />
  );
}
