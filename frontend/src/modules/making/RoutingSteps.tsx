import { ListView, type Column } from "../../views/ListView";

interface Step {
  id: number; routing: number; sequence: number; name: string; work_centre_name: string; is_outside: boolean;
  instructions: string; photo_checks: string; [key: string]: unknown;
}

const lines = (text: string) => text.split("\n").filter((line) => line.trim()).length;

const columns: Column<Step>[] = [
  { key: "name", label: "Step", render: (row) => `${row.sequence} ${row.name}` },
  { key: "work_centre_name", label: "Where", width: "12rem", render: (row) => (row.is_outside ? "Outside" : row.work_centre_name) },
  { key: "instructions", label: "Instructions", width: "9rem", render: (row) => (row.instructions ? "Written" : "") },
  { key: "photo_checks", label: "Photo checks", width: "9rem", render: (row) => (lines(row.photo_checks) || "") },
];

/** Every routing's steps (L11): what each shows the operator at the station, and the photos it asks. */
export default function RoutingSteps() {
  return (
    <ListView<Step>
      title="Routing steps"
      noun={["step", "steps"]}
      endpoint="/api/manufacturing/routing-operations/"
      columns={columns}
      rowKey={(row) => row.id}
      rowHref={(row) => `/making/routing-steps/${row.id}`}
    />
  );
}
