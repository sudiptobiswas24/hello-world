import { Link } from "react-router";

import { useGet } from "../api/hooks";
import { useAccess } from "../auth/me";
import { dateTime } from "../lib/format";

interface MessageRow {
  id: number; template_purpose: string; contact_name: string; to_number: string; status: string; status_label: string;
  failure: string; made_at: string; may_resend: boolean;
}

/**
 * The WhatsApp messages sent about a record, each with how far it got: kept on the record they are about. Asked only
 * of a person who may read them, and shown only where there are some.
 */
export function WhatsAppPanel({ model, id }: { model: string; id: number }) {
  const { can } = useAccess();
  const may = can("core.view_whatsappmessage");
  const rows = useGet<MessageRow[]>("/api/core/whatsapp-messages/", { model, id: String(id) }, may);
  if (!may || !rows.data?.length) return null;
  return (
    <section className="related-list chatter" aria-label="WhatsApp messages">
      <h2>WhatsApp messages</h2>
      <table className="data">
        <tbody>
          {rows.data.map((row) => (
            <tr key={row.id}>
              <td><Link to={`/sales/whatsapp-messages/${row.id}`}>{row.template_purpose}</Link></td>
              <td>{row.contact_name} <span className="muted">{row.to_number}</span></td>
              <td>{row.status_label}{row.failure && <span className="muted"> · {row.failure}</span>}</td>
              <td className="muted">{dateTime(row.made_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
