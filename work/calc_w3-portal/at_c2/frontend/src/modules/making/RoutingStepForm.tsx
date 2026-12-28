import { Link } from "react-router";

import { RecordScreen } from "../../views/RecordScreen";

/**
 * One routing step's instructions and photo checks (L11). Each run copies them at release, so a change here reaches
 * the runs released after it and none on the floor already.
 */
export default function RoutingStepForm() {
  return (
    <RecordScreen
      endpoint="/api/manufacturing/routing-operations/"
      back="/making/routing-steps"
      backLabel="Routing steps"
      newTitle="Routing step"
      heading={(row) => `${String(row.sequence)} ${String(row.name)}`}
      permissions={{ change: "manufacturing.change_routingoperation" }}
      fields={[
        { key: "routing", label: "Routing", readOnly: true,
          show: (row) => <Link to={`/making/routings/${String(row.routing)}`}>Open the routing</Link> },
        { key: "work_centre_name", label: "Where", readOnly: true,
          show: (row) => (row.is_outside ? "Outside" : String(row.work_centre_name || "")) },
        { key: "instructions", label: "Instructions", kind: "textarea", wide: true,
          hint: "What the operator is shown at the station for this step" },
        { key: "photo_checks", label: "Photo checks", kind: "textarea", wide: true,
          hint: "One check a line; each is a photo the operator takes on every run before it closes" },
      ]}
    />
  );
}
