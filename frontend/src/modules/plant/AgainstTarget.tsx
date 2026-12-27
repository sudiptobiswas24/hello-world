import type { ReactNode } from "react";
import { quantity } from "../../lib/format";
import type { Column } from "../../views/DataTable";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown> & { id: string };

const blank = (value: unknown, places: number) => (value === null || value === undefined ? "" : quantity(value as string, places));
const percent = (value: unknown) => (value === null || value === undefined ? "" : `${quantity(value as string, 2)}%`);

/** Over its norm marked, under it plain: the shift worth asking about stands out. */
function overNorm(row: Row): ReactNode {
  if (row.over_norm === null || row.over_norm === undefined) return "";
  const over = String(row.over_norm);
  const under = over.startsWith("-") || !/[1-9]/.test(over);
  const shown = `${under ? "" : "+"}${quantity(over, 2)}`;
  return under ? shown : <span className="pill pill-warn">{shown}</span>;
}

function blend(actual: unknown, norm: unknown) {
  if (actual === null || actual === undefined) return "";
  return `${percent(actual)} of ${quantity(norm as string, 2)}%`;
}

/**
 * Yesterday by machine and shift: what each made and who ran it, its waste against what the specification allows
 * at that stage, and what it made against its target. A machine with a target that booked nothing is a row of its
 * own: the shift it stood is the one to ask about.
 */
export default function AgainstTarget() {
  const columns: Column<Row>[] = [
    { key: "machine", label: "Machine", width: "9rem", render: (row) => `${String(row.section)} · ${row.machine ? String(row.machine) : "no machine named"}` },
    { key: "shift", label: "Shift", width: "5rem", render: (row) => String(row.shift || "Not said") },
    { key: "operators", label: "Ran by", render: (row) => String(row.operators || "Not recorded") },
    // To the gramme a target keeps: rounded to the kilo, 437.3 kg against 520 read 437, which is not 84.1% of 520.
    { key: "made", label: "Made", kind: "quantity", width: "9rem", render: (row) => `${quantity(row.made as string, 3)} ${String(row.unit ?? "")}` },
    { key: "target", label: "Target", kind: "quantity", width: "8rem",
      render: (row) => (row.target === null ? "None set" : `${quantity(row.target as string, 3)} ${String(row.target_unit ?? "")}`) },
    { key: "attainment_percent", label: "Of target", kind: "quantity", width: "7rem", render: (row) => percent(row.attainment_percent) },
    { key: "scrapped", label: "Scrap", kind: "quantity", width: "7rem", render: (row) => blank(row.scrapped, 3) },
    { key: "waste_percent", label: "Waste", kind: "quantity", width: "6rem", render: (row) => percent(row.waste_percent) },
    { key: "norm_percent", label: "Norm", kind: "quantity", width: "6rem", render: (row) => percent(row.norm_percent) },
    { key: "over_norm", label: "Over norm", kind: "quantity", width: "7rem", render: overNorm },
    { key: "masterbatch", label: "Masterbatch", width: "9rem", render: (row) => blend(row.masterbatch_percent, row.masterbatch_norm) },
    { key: "regrind", label: "Regrind", width: "9rem", render: (row) => blend(row.regrind_percent, row.regrind_norm) },
  ];
  return (
    <ReportView<Row[], Row>
      title="Yesterday against target"
      endpoint="/api/manufacturing/work-centres/against-target/"
      params={[{ key: "day", label: "Day", kind: "date", initial: "-1", required: true }]}
      rows={(data) => data}
      columns={columns}
      empty="Nothing was made and no machine has a target."
    />
  );
}
