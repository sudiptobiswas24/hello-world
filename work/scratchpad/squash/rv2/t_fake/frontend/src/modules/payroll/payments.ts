import { date, money } from "../../lib/format";
import type { FieldDef } from "../../views/RecordScreen";

type Row = Record<string, unknown>;

/**
 * A payment a pay-side form takes, offered only where the record's own check would take it: posted, standing and
 * applied to nothing, in the direction asked, narrowed by the record it settles (the person, the account, the bank
 * file: apps/hr/pay_api.py PayingPaymentViewSet). Every payroll picker of a payment comes through here. hr0 narrowed
 * a settlement's Pay alone, and Owed back's, an advance's and a bank file's pickers went on offering every payment
 * in the company, drafts and the wrong way round included, refused only after the pick (review2).
 */
export const paymentPick = (query: Record<string, string>): FieldDef["pick"] => ({
  endpoint: "/api/hr/payments/", permission: "accounting.view_payment", query: { unapplied: "true", ...query },
  label: (row: Row) => `${String(row.number)} · ${money(row.amount as string)} · ${date(row.payment_date as string)} · ${String(row.party_name ?? "")}`,
});

/** The id a draft holds, as a query sends it: empty while nothing is chosen, which the server answers with nothing. */
export const chosen = (value: unknown) => (value === null || value === undefined ? "" : String(value));
