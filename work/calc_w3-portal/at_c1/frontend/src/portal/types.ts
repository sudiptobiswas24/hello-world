/** What /api/portal/ answers (apps/portal/api.py). Money and quantities arrive as exact strings. */

export interface SummaryData {
  name: string;
  email: string;
  party: string;
  company: string;
  base_currency: string;
  amount_due: string;
  /** What is overdue in each currency the account is in (a statement adds up one at a time). */
  overdue: { currency: string; amount: string }[];
  open_orders: number;
  open_complaints: number;
  artwork_waiting: number;
  complaint_categories: [string, string][];
  time_zone: string;
}

export interface OrderLine {
  item: string;
  name: string;
  their_line?: string;
  their_code?: string;
  quantity: string | null;
  uom: string;
  unit_price: string | null;
  amount: string;
  shipped: string | null;
  to_come: string | null;
}

export interface Order {
  id: number;
  number: string;
  order_date: string;
  reference: string;
  customer_po_date: string | null;
  status: string;
  status_label: string;
  sample: string;
  sample_label: string;
  currency: string;
  subtotal: string;
  tax: string;
  total: string;
  lines: OrderLine[];
  deliveries: { id: number; number: string; date: string; is_return: boolean }[];
  invoices: { id: number; number: string; date: string }[];
  /** The papers it prints as (apps/portal/api.py refused_paper): none of a cancelled order. */
  papers: ("acknowledgement" | "proforma")[];
}

export interface Delivery {
  id: number;
  number: string;
  delivery_date: string;
  order: string;
  order_id: number;
  is_return: boolean;
  returns: string;
  lr_number: string;
  lr_date: string | null;
  vehicle_number: string;
  received_on: string | null;
  received_by: string;
  invoice_number: string;
  lines: { item: string; name: string; quantity: string; uom: string; lots: string[] }[];
}

export interface Invoice {
  id: number;
  number: string;
  kind: string;
  invoice_date: string;
  due_date: string | null;
  reference: string;
  currency: string;
  order: string;
  against: string;
  subtotal: string;
  tax: string;
  total: string;
  amount_due: string;
  overdue: boolean;
}

export interface StatementData {
  currency: string;
  /** Every currency the account is in; the statement reads one at a time. */
  currencies: string[];
  as_of: string;
  since: string | null;
  opening_balance: string;
  closing_balance: string;
  overdue: string;
  entries: { date: string; kind: string; reference: string; description: string; debit: string; credit: string; balance: string }[];
}

export interface Complaint {
  id: number;
  number: string;
  received_on: string;
  category: string;
  category_label: string;
  description: string;
  quantity_affected: string | null;
  status: string;
  status_label: string;
  root_cause: string;
  decided_on: string | null;
  rejection_reason: string;
  reopened_reason: string;
  batches: string[];
}

export interface ArtworkVersion {
  id: number;
  artwork: number;
  title: string;
  item: string;
  item_name: string;
  number: number;
  changes: string;
  file_reference: string;
  status: string;
  status_label: string;
  sent_on: string | null;
  decided_on: string | null;
  decided_by: string;
  decision_note: string;
  is_latest: boolean;
  files: { id: number; name: string; size: number }[];
}

export interface Tender {
  id: number;
  number: string;
  reference: string;
  title: string;
  due_on: string;
  status: string;
  status_label: string;
  submitted_on: string | null;
  result_on: string | null;
  our_bid: string | null;
  order: string;
}
