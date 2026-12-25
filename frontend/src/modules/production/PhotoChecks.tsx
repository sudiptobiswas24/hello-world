import { dateTime } from "../../lib/format";
import { ListView, type Column } from "../../views/ListView";

interface Photo {
  id: number; taken_at: string; run: string; step: string; check_name: string; taken_by_name: string;
  machine_code: string; state: string; [key: string]: unknown;
}

const columns: Column<Photo>[] = [
  { key: "taken_at", label: "Taken", sort: "taken_at", width: "11rem", render: (row) => dateTime(row.taken_at) },
  { key: "run", label: "Run", width: "8rem" },
  { key: "step", label: "Step", width: "10rem" },
  { key: "check_name", label: "Check" },
  { key: "machine_code", label: "Machine", width: "7rem" },
  { key: "taken_by_name", label: "Taken by", width: "13rem" },
  { key: "state", label: "State", width: "7rem", render: (row) => (row.state === "void" ? "Void" : "Standing") },
];

/** The photos the stations took for their runs' checks (L11), newest first. */
export default function PhotoChecks() {
  return (
    <ListView<Photo>
      title="Photo checks"
      noun={["photo", "photos"]}
      endpoint="/api/manufacturing/photo-checks/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/production/photo-checks/${row.id}`}
      searchHint="Check, run or who took it"
      facets={[{ label: "Standing", params: { voided_at__isnull: "true" } }, { label: "Void", params: { voided_at__isnull: "false" } }]}
    />
  );
}
