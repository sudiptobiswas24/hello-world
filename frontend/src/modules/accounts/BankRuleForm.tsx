import { RecordScreen } from "../../views/RecordScreen";
import { ACCOUNT, MONEY_ACCOUNT, PARTY } from "./refs";

/**
 * One rule: the narration's text, the amount range and direction it fits, and what such a line is: posted to an
 * account, or money from or to a party (matched to their payment of that amount, or recorded as one when accepted,
 * against what the rule says it settles).
 */
export default function BankRuleForm() {
  return (
    <RecordScreen
      endpoint="/api/accounting/bank-rules/"
      trail="accounting.bankrule"
      back="/accounts/bank-rules"
      backLabel="Bank rules"
      newTitle="New bank rule"
      heading={(row) => String(row.name ?? "")}
      permissions={{ add: "accounting.add_bankrule", change: "accounting.change_bankrule", delete: "accounting.delete_bankrule" }}
      fields={[
        { key: "name", label: "Name", hint: "Bank charges, Interest, Hooghly's NEFT" },
        { key: "narration_contains", label: "Narration holds", hint: "Any case. Empty: any narration" },
        { key: "direction", label: "Direction", kind: "choice", choices: [["", "In or out"], ["in", "Money in"], ["out", "Money out"]], initial: "" },
        { key: "amount_from", label: "Amount from", kind: "money", hint: "Either way; empty: no least" },
        { key: "amount_to", label: "Amount to", kind: "money", hint: "Either way; empty: no most" },
        { key: "bank_account", label: "Bank", kind: "pick", pick: MONEY_ACCOUNT, hint: "Empty: every bank" },
        { key: "action", label: "Such a line is", kind: "choice", choices: [["post", "Posted to an account"], ["party", "Money from or to a party"]], initial: "post" },
        // A party's money settles what the account says, as Money paid's Settles box does: empty, what customers or
        // vendors owe or are owed, which one of the staff never is (a salary refund went to trade receivables).
        { key: "account", label: "Account", kind: "pick", pick: ACCOUNT, hint: "Posting: where it goes. A party's money: what it settles; empty, what customers or vendors owe or are owed" },
        { key: "party", label: "Party", kind: "pick", pick: PARTY },
        { key: "priority", label: "Order", kind: "integer", initial: 100, hint: "Lower is asked first" },
        { key: "is_active", label: "On", kind: "bool", initial: true },
      ]}
    />
  );
}
