import { Link } from "react-router";

import { ReportView, type ParamDef } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: string };
interface Report { count: number; results: Record<string, unknown>[] }

const PARAMS: ParamDef[] = [
  { key: "side", label: "Of", kind: "choice", choices: [["", "Both"], ["payable", "Vendors"], ["receivable", "Customers"]] },
];

/**
 * What the replies that differ leave to clear: each of a party's items not yet dealt with, and what their items do not
 * explain of the difference, against the balance each letter told. Oldest run first.
 */
export default function ConfirmationDifferences() {
  return (
    <ReportView<Report, Row>
      title="Differences to clear"
      endpoint="/api/accounting/balance-confirmations/differences/"
      params={PARAMS}
      rows={(data) => data.results.map((row, index) => ({ ...row, id: `${String(row.confirmation)}-${String(row.item ?? "rest")}-${index}` }))}
      columns={[
        { key: "as_at", label: "As at", kind: "date", width: "8rem" },
        { key: "number", label: "Letter", width: "11rem",
          render: (row) => <Link to={`/accounts/confirmation-letters/${String(row.confirmation)}`}>{String(row.number)}</Link> },
        { key: "party", label: "Party", width: "7rem" },
        { key: "party_name", label: "" },
        { key: "ours", label: "Ours", kind: "money", width: "9rem" },
        { key: "theirs", label: "Theirs", kind: "money", width: "9rem" },
        { key: "reference", label: "Their ref.", width: "8rem" },
        { key: "date", label: "Dated", kind: "date", width: "8rem" },
        { key: "amount", label: "To clear", kind: "money", width: "9rem" },
        { key: "description", label: "What it is" },
      ]}
      empty="Nothing to clear: every reply agrees, or every item has been dealt with."
    />
  );
}
