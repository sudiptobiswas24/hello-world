import { dateTime } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { RecordScreen, type FieldDef } from "../../views/RecordScreen";
import { byHand, exchangesPanel, throughTheGsp, wayLabel } from "./portal";

type Row = Record<string, unknown> & { id: number };

const INVOICE: FieldDef["pick"] = {
  endpoint: "/api/sales/invoices/", permission: "sales.view_invoice", query: { posted: "true" },
  label: (row: Row) => `${String(row.number)} · ${String(row.customer_name)}`,
};
const DELIVERY: FieldDef["pick"] = {
  endpoint: "/api/sales/deliveries/", permission: "sales.view_delivery", query: { posted: "true" },
  label: (row: Row) => `${String(row.number)} · ${String(row.customer_name)}`,
};
const CHALLAN: FieldDef["pick"] = {
  endpoint: "/api/manufacturing/job-work-challans/", permission: "manufacturing.view_jobworkchallan", query: { posted: "true" },
  label: (row: Row) => `${String(row.number)} · ${String(row.job_worker_name)}`,
};
const json = (value: unknown) => <pre className="payload">{JSON.stringify(value, null, 2)}</pre>;
const when = (value: unknown) => (value ? dateTime(String(value)) : "—");
const CANCEL_REASONS: [string, string][] = [["1", "Duplicate"], ["2", "Order cancelled"], ["3", "Data entry mistake"], ["4", "Others"]];
const VEHICLE_REASONS: [string, string][] = [["1", "Breakdown"], ["2", "Transhipment"], ["3", "Others"], ["4", "First time"]];
const EXTEND_REASONS: [string, string][] = [["1", "Natural calamity"], ["2", "Law and order"], ["4", "Transhipment"], ["5", "Accident"], ["99", "Others"]];
const standing = (row: Record<string, unknown>) => Boolean(row.number) && !row.cancelled_at;

/** Where the goods are now, asked by every change on the road (the portal's fromPlace and fromState). */
const WHERE: FieldDef[] = [
  { key: "from_place", label: "Where the goods are now" },
  { key: "from_state", label: "Its state code", hint: "Two digits: 27 Maharashtra, 29 Karnataka" },
];
const VEHICLE: FieldDef[] = [
  { key: "vehicle_number", label: "The vehicle now" },
  { key: "reason", label: "Why", kind: "choice", choices: VEHICLE_REASONS },
  { key: "remarks", label: "Remarks", hint: "Needed for Others" },
  ...WHERE,
  { key: "transport_doc_number", label: "LR number", hint: "Where a new LR was made" },
  { key: "transport_doc_date", label: "LR date", kind: "date" },
];
const EXTENSION: FieldDef[] = [
  { key: "reason", label: "Why", kind: "choice", choices: EXTEND_REASONS },
  { key: "remarks", label: "What happened" },
  { key: "remaining_km", label: "Distance still to go (km)", kind: "integer" },
  ...WHERE,
  { key: "from_pincode", label: "Its PIN" },
  { key: "vehicle_number", label: "Vehicle", hint: "Left empty, the one it moves on now" },
];
const AT: FieldDef = { key: "at", label: "When the portal made it", hint: "YYYY-MM-DDTHH:MM" };

const UPDATE_COLUMNS: Column<Row>[] = [
  { key: "at", label: "When", width: "10rem", render: (row) => when(row.at) },
  { key: "kind_label", label: "What changed", width: "12rem" },
  { key: "vehicle_number", label: "Vehicle", width: "8rem" },
  { key: "reason_label", label: "Why", width: "9rem" },
  { key: "from_place", label: "Where" },
  { key: "valid_until", label: "Valid until", width: "10rem", render: (row) => when(row.valid_until) },
  { key: "through_gsp", label: "How", width: "7rem", render: (row) => (row.through_gsp ? "GSP" : "By hand") },
];

/**
 * The movement of goods a GST e-way bill covers: built from an invoice, a delivery or a job-work challan with the
 * vehicle and distance, generated on the portal (through the plant's GSP, or by hand and its number recorded),
 * changed on the road (a new vehicle, a longer validity) and cancelled within a day. One bill goes one way.
 */
export default function EwayBillForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/eway-bills/"
      back="/accounts/eway-bills"
      backLabel="E-way bills"
      newTitle="New e-way bill"
      heading={(row) => String(row.number || row.vehicle_number || "E-way bill")}
      state={(row) => (row.cancelled_at ? { label: "Cancelled", tone: "draft" } : row.number ? { label: "Generated", tone: "done" } : { label: "To generate", tone: "open" })}
      permissions={{ add: "gst.add_ewaybill", delete: "gst.delete_ewaybill" }}
      editable={(row) => !row.number}
      deletable={(row) => !row.number && row.way !== "portal"}
      fields={[
        { key: "invoice", label: "For invoice", kind: "pick", pick: INVOICE, newOnly: true, hint: "One of invoice, delivery or challan" },
        { key: "carried_on", label: "Which truck", kind: "pick", pick: DELIVERY, newOnly: true,
          hint: "Only where the invoice went on several deliveries: the one this bill is for" },
        { key: "delivery", label: "Or job-work delivery", kind: "pick", pick: DELIVERY, newOnly: true },
        // The server refuses a job-work delivery's bill without it (O578): what goes back is the customer's material
        // and the conversion together, which no document of ours prices.
        { key: "declared_value", label: "Value going back", kind: "money", newOnly: true,
          hint: "For a job-work delivery only: the customer's material and the conversion together" },
        { key: "challan", label: "Or job-work challan", kind: "pick", pick: CHALLAN, newOnly: true },
        { key: "mode", label: "Mode", kind: "choice", choices: [["1", "Road"], ["2", "Rail"], ["3", "Air"], ["4", "Ship"]], initial: "1", createOnly: true },
        { key: "distance_km", label: "Distance (km)", kind: "integer", createOnly: true },
        { key: "transporter_id", label: "Transporter GSTIN or id", createOnly: true },
        { key: "transporter_name", label: "Transporter", createOnly: true },
        { key: "vehicle_number", label: "Vehicle", createOnly: true },
        { key: "vehicle_type", label: "Vehicle type", kind: "choice", choices: [["R", "Regular"], ["O", "Over-dimensional cargo"]], initial: "R", createOnly: true },
        { key: "transport_doc_number", label: "LR or RR number", createOnly: true },
        { key: "transport_doc_date", label: "LR date", kind: "date", createOnly: true },
        { key: "document_number", label: "Moves on", readOnly: true, existingOnly: true },
        { key: "carried_on_number", label: "Truck (delivery)", readOnly: true, existingOnly: true },
        { key: "required_because", label: "Why it is needed", readOnly: true, existingOnly: true, wide: true },
        { key: "way", label: "How it went", readOnly: true, existingOnly: true, show: wayLabel },
        { key: "number", label: "Number", readOnly: true, existingOnly: true },
        { key: "vehicle_now", label: "Vehicle now", readOnly: true, existingOnly: true, show: (row) => String(row.vehicle_now || "—") },
        { key: "valid_until_now", label: "Valid until", readOnly: true, existingOnly: true, show: (row) => when(row.valid_until_now) },
        { key: "payload", label: "What is sent", readOnly: true, existingOnly: true, wide: true, show: (row) => json(row.payload) },
      ]}
      actions={[
        { label: "Generate through the GSP", path: "generate", permission: "gst.change_ewaybill", primary: true,
          when: (row) => !row.number && !row.cancelled_at && throughTheGsp(row), done: "Generated on the portal" },
        { label: "Record the number", path: "record", permission: "gst.change_ewaybill",
          when: (row) => !row.number && byHand(row), done: "Number recorded", fields: [
            { key: "number", label: "E-way bill number" },
            { key: "generated_at", label: "Generated at", hint: "YYYY-MM-DDTHH:MM" },
            { key: "valid_until", label: "Valid until", hint: "YYYY-MM-DDTHH:MM" },
          ] },
        { label: "Change the vehicle", path: "update-vehicle", permission: "gst.change_ewaybill",
          when: (row) => standing(row) && row.way === "portal", done: "The portal has the new vehicle", fields: VEHICLE },
        { label: "Extend it", path: "extend", permission: "gst.change_ewaybill",
          when: (row) => standing(row) && row.way === "portal", done: "Extended on the portal", fields: EXTENSION },
        { label: "Record a change of vehicle", path: "record-vehicle", permission: "gst.change_ewaybill",
          when: (row) => standing(row) && row.way === "hand", done: "Change of vehicle recorded",
          fields: [AT, ...VEHICLE, { key: "valid_until", label: "Valid until", hint: "Only where it had no vehicle before: the validity the portal gave" }] },
        { label: "Record an extension", path: "record-extension", permission: "gst.change_ewaybill",
          when: (row) => standing(row) && row.way === "hand", done: "Extension recorded",
          fields: [AT, ...EXTENSION, { key: "valid_until", label: "New validity", hint: "YYYY-MM-DDTHH:MM, as the portal gave it" }] },
        { label: "Cancel through the GSP", path: "cancel-on-portal", permission: "gst.change_ewaybill", danger: true,
          when: (row) => standing(row) && row.way === "portal", done: "Cancelled on the portal", fields: [
            { key: "reason", label: "Why", kind: "choice", choices: CANCEL_REASONS },
            { key: "remarks", label: "Remarks", wide: true },
          ] },
        { label: "Cancel it", path: "cancel", permission: "gst.change_ewaybill", danger: true,
          when: (row) => standing(row) && row.way === "hand", done: "Cancelled", fields: [
            { key: "reason", label: "Why", kind: "choice", choices: CANCEL_REASONS },
            { key: "remarks", label: "Remarks", wide: true },
          ] },
      ]}
      panels={[
        { title: "On the road", permission: "gst.view_ewaybill", endpoint: "", query: () => ({}),
          rows: (record) => (record.updates as Row[] | undefined) ?? [], columns: UPDATE_COLUMNS },
        exchangesPanel("gst.view_ewaybill"),
      ]}
    />
  );
}
