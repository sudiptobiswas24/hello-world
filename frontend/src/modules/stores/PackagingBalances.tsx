import { ReportView, type ParamDef } from "../../views/ReportView";

interface Row { party: number; party_name: string; packaging: number; packaging_code: string; packaging_name: string;
  ours_with_them: number; theirs_with_us: number; deposit_ours: string; deposit_theirs: string; last_moved_on: string | null;
  [key: string]: unknown }

const PARAMS: ParamDef[] = [];

/** Who holds whose packaging now, and the deposit standing on it: replayed from the movements. */
export default function PackagingBalances() {
  return (
    <ReportView<Row[], Row>
      title="Packaging with parties"
      endpoint="/api/inventory/packaging-movements/balances/"
      params={PARAMS}
      rows={(data) => data.map((row) => ({ ...row, id: `${row.party}-${row.packaging}` }))}
      columns={[
        { key: "party_name", label: "Party" },
        { key: "packaging_code", label: "Packaging", width: "8rem" },
        { key: "ours_with_them", label: "Ours with them", width: "9rem", render: (row) => String(row.ours_with_them) },
        { key: "deposit_ours", label: "Their deposit", kind: "money", width: "9rem" },
        { key: "theirs_with_us", label: "Theirs with us", width: "9rem", render: (row) => String(row.theirs_with_us) },
        { key: "deposit_theirs", label: "Our deposit", kind: "money", width: "9rem" },
        { key: "last_moved_on", label: "Last moved", kind: "date", width: "8rem" },
      ]}
      empty="Nobody holds any returnable packaging."
    />
  );
}
