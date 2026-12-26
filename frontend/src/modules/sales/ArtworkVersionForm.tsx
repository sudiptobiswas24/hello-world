import { RecordScreen } from "../../views/RecordScreen";
import { VERSION_STATUS, VERSION_TONES } from "./artworkRefs";

/**
 * One version of a bag's artwork: drawn, sent to the customer, answered by them. Each step has its way back: a
 * version sent is taken back to a draft before they answer; an answer they withdraw waits on them again.
 */
export default function ArtworkVersionForm() {
  return (
    <RecordScreen
      endpoint="/api/sales/artwork-versions/"
      back="/sales/artworks"
      backLabel="Artwork"
      newTitle="New version"
      heading={(row) => `${String(row.artwork_title ?? "")} v${String(row.number ?? "")}`}
      state={(row) => ({ label: VERSION_STATUS[String(row.status)] ?? String(row.status), tone: VERSION_TONES[String(row.status)] ?? "draft" })}
      permissions={{ add: "sales.add_artworkversion", change: "sales.change_artworkversion", delete: "sales.delete_artworkversion" }}
      editable={(row) => row.status === "draft"}
      deletable={(row) => row.status === "draft"}
      fields={[
        { key: "customer_name", label: "Customer", readOnly: true, existingOnly: true },
        { key: "changes", label: "What it changes", kind: "textarea", wide: true },
        { key: "file_reference", label: "Drawing", hint: "Its file name, or the mail it went in" },
        { key: "sent_on", label: "Sent on", kind: "date", readOnly: true, existingOnly: true },
        { key: "decided_by", label: "Answered by", readOnly: true, existingOnly: true },
        { key: "decided_on", label: "Answered on", kind: "date", readOnly: true, existingOnly: true },
        { key: "decision_note", label: "What they said", readOnly: true, existingOnly: true },
      ]}
      actions={[
        { label: "Send", path: "send", permission: "sales.change_artworkversion", primary: true,
          when: (row) => row.status === "draft" && Boolean(row.is_latest),
          fields: [{ key: "on_date", label: "Sent on", kind: "date" }], done: (row) => `v${String(row.number)} sent` },
        { label: "Take back", path: "unsend", permission: "sales.change_artworkversion", when: (row) => row.status === "sent",
          done: (row) => `v${String(row.number)} back to a draft` },
        { label: "Approved", path: "decide", permission: "sales.decide_artworkversion", primary: true,
          when: (row) => row.status === "sent" && Boolean(row.is_latest),
          fields: [
            { key: "by", label: "Approved by", hint: "Who at the customer" },
            { key: "note", label: "Note", kind: "textarea" },
            { key: "on_date", label: "Approved on", kind: "date" },
          ],
          body: (values) => ({ ...values, approved: true }), done: (row) => `v${String(row.number)} approved` },
        { label: "Rejected", path: "reject", url: (row) => `/api/sales/artwork-versions/${String(row.id)}/decide/`,
          permission: "sales.decide_artworkversion", when: (row) => row.status === "sent" && Boolean(row.is_latest),
          fields: [
            { key: "by", label: "Rejected by", hint: "Who at the customer" },
            { key: "note", label: "What they asked to change", kind: "textarea" },
            { key: "on_date", label: "Rejected on", kind: "date" },
          ],
          body: (values) => ({ ...values, approved: false }), done: (row) => `v${String(row.number)} rejected` },
        { label: "Withdraw the answer", path: "withdraw_decision", permission: "sales.decide_artworkversion", danger: true,
          when: (row) => (row.status === "approved" || row.status === "rejected") && Boolean(row.is_latest),
          fields: [{ key: "note", label: "Why", kind: "textarea" }], done: (row) => `v${String(row.number)} waits on the customer again` },
      ]}
    />
  );
}
