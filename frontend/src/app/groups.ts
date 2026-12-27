/**
 * Each module's screens in menus, in the order the work runs: the documents
 * first, then what is reported from them, then what is set up once.
 *
 * Sales offered 33 screens in one row of tabs, Accounts 37 (O392). Every
 * screen a module registers is in exactly one group here; apps/web/tests.py
 * (EveryScreenIsInOneGroupTests) holds that. A screen this list misses would
 * still be offered, under "Other", and the test says which.
 */
export const GROUPS: Record<string, [string, string[]][]> = {
  sales: [
    ["Orders", ["tenders", "quotations", "orders", "artworks", "pending-orders", "deliveries", "unacknowledged", "releases", "call-offs", "supplied-items"]],
    ["Invoicing", ["invoices", "receipts", "recurring", "variation-bills", "reminders", "claims", "bad-debts", "exports", "igst-refunds", "export-incentives", "rodtep-scrips"]],
    ["Customers", ["customers", "portal-accounts", "whatsapp-opt-ins", "whatsapp-messages", "leads", "opportunities", "pipeline", "board", "activities", "activity-plans", "campaigns"]],
    ["Pricing", ["price-lists", "price-indices", "price-clauses", "item-terms"]],
    ["Team", ["reps", "teams", "targets", "commission-plans", "commission"]],
    ["Brokers", ["broker-schemes", "broker-commission", "broker-bills"]],
    ["Reporting", ["aging", "revenue", "margins", "targets-report", "export-proceeds"]],
    ["Configuration", ["reminder-levels", "sales-settings", "quotation-templates", "realisation-periods", "incentive-rates"]],
  ],
  purchasing: [
    ["Orders", ["requisitions", "to-quote", "rfqs", "orders", "blanket-orders", "reorder", "rate-contracts", "rate-differences"]],
    ["Receiving", ["goods-in", "receive-by-scan", "weight-claims", "unbilled-freight", "draw-consignment"]],
    ["Bills", ["bills", "payments", "payment-run", "bills-of-entry", "licences"]],
    ["Vendors", ["vendors", "vendor-prices", "receiving-tolerances"]],
    ["Reporting", ["pending-lines", "aging", "billed-not-held", "vendor-scorecard", "export-obligations"]],
    ["Configuration", ["reorder-rules", "budgets", "approval-policies", "customs-valuation", "obligation-rules"]],
  ],
  production: [
    ["Shop floor", ["work-orders", "open-jobs", "photo-checks", "board", "schedule", "gantt", "issues", "output", "time", "bales", "rolls", "fabric-metres", "rebatches"]],
    ["Planning", ["plan", "planned", "plan-actions", "planned-for", "promise", "master-schedule", "forecasts",
      "forecast-from-history", "shipment-history", "levels", "uncovered", "forecast-coverage"]],
    ["Reporting", ["station-report", "operator-yield", "scrap", "step-counts", "profitability", "still-out"]],
    ["Configuration", ["planning-settings", "routes"]],
  ],
  making: [
    ["Specifications", ["bags", "fabrics", "tapes", "films", "liners", "designs"]],
    ["Bills and routings", ["boms", "change-orders", "routings", "routing-steps"]],
    ["Costing", ["cost-sheets", "cost-versions", "why-it-costs", "material-rates", "stage-rates", "quote-policies"]],
    ["Floor setup", ["work-centres", "machines", "shifts", "crews", "crew-on-a-day", "tools", "re-engravings", "wearing-out", "setup-families", "changeovers"]],
    ["Configuration", ["manufacturing-settings", "scrap-reasons", "stoppage-reasons"]],
  ],
  plant: [
    ["Production", ["morning", "daily", "against-target", "wastage", "targets", "losses", "hours-lost", "stoppages"]],
    ["Counters", ["machine-counters", "counter-readings"]],
    ["Maintenance", ["faults", "due", "calendar", "jobs", "breakdowns", "schedules", "critical-spares", "equipment", "warranties"]],
    ["Energy", ["energy", "idle-energy", "readings", "meters", "tariffs"]],
  ],
  quality: [
    ["Inspection", ["inspections", "awaiting-decision", "batch-status", "supplier-certificates", "sampling"]],
    ["Issues", ["alerts", "complaints"]],
    ["Analysis", ["control-chart", "certificates"]],
    ["BIS", ["isi-markings", "bis-due", "bis-records", "bis-licences", "bis-tests"]],
    ["Calibration", ["calibration-due", "instruments", "calibrations"]],
    ["Configuration", ["plans", "characteristics", "quality-settings"]],
  ],
  accounts: [
    ["Ledger", ["journals", "chart", "recurring-journals", "prepaids", "cheques", "vendor-files", "bank-statements", "bank-rules", "bank-cut-off", "bank-import", "cost-centres"]],
    ["GST", ["gst", "gstr2b", "e-invoices", "eway-bills", "where-goods-went", "ports", "self-invoices", "payment-vouchers", "gst-challans",
      "gst-cash-ledger", "itc-ledger", "credit-reversals", "blocked-credits", "gst-set-off-working", "gst-set-offs",
      "gst-ledger-accounts",
      "gstr9", "gstr9c", "annual-returns"]],
    ["TDS and TCS", ["tds-deducted", "tds-challans", "tds-return", "customer-tds", "tcs-collected", "tcs-challans",
      "tcs-return", "tcs-declarations", "tcs-certificates",
      "tds-charges-owed", "tds-charges", "tds-statements",
      "form-26as", "deductor-tans"]],
    ["Assets", ["assets", "asset-register", "fixed-asset-schedule", "tax-depreciation", "asset-categories", "useful-lives"]],
    ["Period end", ["periods", "restatements", "budgets", "bad-debts", "balance-confirmations", "confirmation-letters",
      "confirmation-differences", "statutory-calendar"]],
    ["Reporting", ["trial-balance", "profit-and-loss", "balance-sheet", "schedule-iii-balance-sheet", "schedule-iii-profit-and-loss",
      "cash-flow", "day-book", "costs-by-centre", "budget-report",
      "bank-stock-statement", "msme-payments"]],
  ],
  payroll: [
    ["Employees", ["employees", "attendance", "attendance-gaps", "half-punches", "punch-file", "leave", "timesheets", "claims", "appraisals",
      "departments", "comp-offs", "employee-documents", "papers-due", "training"]],
    ["Pay", ["runs", "my-payslips", "my-tax-year", "pay-details", "salary-files", "advances", "owed-back", "bonus", "gratuity",
      "pay-revisions", "final-settlements", "settlement-worksheet"]],
    ["Statutory", ["dues", "remittances", "registers", "statutory-figures", "minimum-wages", "salary-tax", "tax-years",
      "salary-tax-return", "salary-tax-statements", "labour-contractors",
      "labour-registers", "accidents", "accident-register"]],
    ["Recruitment", ["openings", "applicants"]],
    ["Configuration", ["pay-components", "leave-policies", "leave-entitlements", "leave-year-closes"]],
  ],
  stores: [
    ["Stock", ["on-hand", "movements", "reserved", "batches"]],
    ["Operations", ["scan", "picking", "transfers", "adjustments", "counts", "job-work", "customer-material",
      "customer-material-back", "indents", "issues", "issue-returns", "packaging-movements",
      "cycle-count-due"]],
    ["Gate", ["gate", "gate-passes", "weighings"]],
    ["Items", ["items", "item-templates", "item-attributes"]],
    ["Reporting", ["value", "against-books", "slow-moving", "negative", "ageing", "movement-summary",
      "batches-expiring", "consignment", "packaging-balances"]],
    ["Configuration", ["warehouses", "bins", "reasons", "packaging-types", "classification"]],
  ],
  settings: [
    ["People", ["logins", "role-proposals", "sign-ins"]],
    ["Company", ["company", "letterhead", "numbering", "downtime-books", "plant-gst", "books-opening", "gst-registrations", "licences", "luts", "gst-returns-filed", "custom-fields"]],
    ["Taxes", ["taxes", "tax-groups", "fiscal-positions", "tds-sections", "tds-rates", "tcs-sections", "tcs-rates", "bank-rates",
      "gst-figures", "gst-rates",
      "due-dates", "tds-figures"]],
    ["Masters", ["currencies", "exchange-rates", "countries", "units", "payment-terms", "party-tags", "charge-types"]],
    ["System", ["health", "edit-log", "problems", "import", "seeded-defaults", "rules", "approval-stages", "whatsapp-templates"]],
  ],
};
