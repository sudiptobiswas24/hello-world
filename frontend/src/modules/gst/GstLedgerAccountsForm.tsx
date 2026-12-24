import { RecordScreen } from "../../views/RecordScreen";
import { KEPT_ACCOUNT } from "../purchasing/refs";

const account = (key: string, label: string, hint?: string) => ({ key, label, kind: "pick" as const, pick: KEPT_ACCOUNT, hint });

/**
 * Where the credit ledger's own entries post: the input and output tax account of each head (each must be the
 * one a tax books to), the account standing for the electronic cash ledger, and where reversed, blocked and lapsed
 * credit, interest and late fee go. Set up once; an entry keeps the accounts it used, so a change moves nothing booked.
 */
export default function GstLedgerAccountsForm() {
  return (
    <RecordScreen
      endpoint="/api/gst/ledger-accounts/"
      back="/accounts/gst-ledger-accounts"
      backLabel="GST ledger accounts"
      newTitle="Set up the GST ledger accounts"
      heading={() => "GST ledger accounts"}
      permissions={{ add: "gst.add_gstledgers", change: "gst.change_gstledgers" }}
      fields={[
        account("input_igst", "Input IGST"), account("input_cgst", "Input CGST"), account("input_sgst", "Input SGST"),
        account("input_cess", "Input cess"),
        account("output_igst", "Output IGST"), account("output_cgst", "Output CGST"), account("output_sgst", "Output SGST"),
        account("output_cess", "Output cess"),
        account("cash_ledger", "Electronic cash ledger", "An asset account of its own"),
        account("credit_on_hold", "Credit on hold (Rule 37)", "An asset account"),
        account("blocked_credit", "Blocked credit (s.17(5))", "An expense account"),
        account("lapsed_credit", "Lapsed credit (s.16(4))", "An expense account"),
        account("interest", "Interest (s.50)", "An expense account"),
        account("late_fee", "Late fee (s.47)", "An expense account"),
        { key: "turnover_band", label: "Last year's turnover", kind: "choice",
          choices: [["1.5", "Up to 1.5 crore"], ["5", "Up to 5 crore"], ["above", "Above 5 crore"]] },
        { key: "opening_igst", label: "Opening IGST credit", kind: "money", hint: "The credit ledger before the first set-off here" },
        { key: "opening_cgst", label: "Opening CGST credit", kind: "money" },
        { key: "opening_sgst", label: "Opening SGST credit", kind: "money" },
        { key: "opening_cess", label: "Opening cess credit", kind: "money" },
      ]}
    />
  );
}
