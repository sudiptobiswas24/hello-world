import type { ComponentType } from "react";

type Loader = () => Promise<{ default: ComponentType }>;

/**
 * Every screen the application has, in one list: the navigation, the
 * routes and the command palette all read it, so a screen cannot be
 * reachable from one and missing from another.
 *
 * `permission` is the one the server checks to read what the screen
 * shows; a screen is offered to whoever holds it. `detail` is the screen
 * for one record (`path/:id`), and for a new one (`path/new`) to whoever
 * holds `create`.
 */
export interface Screen {
  path: string; // under the module, e.g. "invoices"
  label: string;
  permission: string;
  keywords?: string;
  load: Loader;
  detail?: Loader;
  /**
   * The form a record is changed in (`path/:id/edit`), where its own page
   * (`detail`) is about it rather than the form: an account opens on its
   * ledger.
   */
  edit?: Loader;
  create?: string;
  /**
   * One record of it as said after "New" in the palette, where its label does not make one (lib/words.ts singular):
   * "Calls and visits" is a call or a visit, "Logins and roles" a login, "Gate register" a vehicle visit.
   */
  singular?: string;
  /** Reached from other screens, not offered in the navigation. */
  hidden?: boolean;
  /** Further permissions the screen's other reads need (its detail, a panel). */
  also?: string[];
  /**
   * A master every role reads (currencies, units) is offered in the
   * navigation only to whoever keeps it; the rest reach a record of it
   * from where it is used.
   */
  keep?: string;
  /**
   * What the Help button in the top bar says on this screen (shell/Help.tsx): what it is, in a sentence, and the
   * steps of its work in order. Kept here, with the screen, so a screen and its help are added together; a screen
   * with none yet shows what every list does.
   */
  help?: ScreenHelp;
}

export interface ScreenHelp {
  what: string;
  steps: string[];
}

/** Whether to offer a screen: what it reads first, and everything else it needs. */
export function offered(screen: Screen, can: (permission: string) => boolean): boolean {
  return !screen.hidden && can(screen.permission) && (screen.also ?? []).every(can)
    && (!screen.keep || can(screen.keep));
}

export interface Module {
  key: string;
  label: string;
  icon: IconName;
  screens: Screen[];
}

export type IconName = "home" | "sales" | "purchasing" | "stock" | "production" | "making" | "plant" | "quality" | "accounts" | "people" | "settings";

export const MODULES: Module[] = [
  {
    key: "sales",
    label: "Sales",
    icon: "sales",
    screens: [
      {
        path: "pending-orders", label: "Pending orders", permission: "sales.view_salesorder",
        keywords: "open order lines backlog due late overdue undelivered excel", load: () => import("../modules/sales/PendingOrders"),
      },
      {
        path: "unacknowledged", label: "Not yet signed for", permission: "sales.view_delivery",
        keywords: "proof of delivery pod received grn acknowledgement", load: () => import("../modules/sales/Unacknowledged"),
      },
      {
        path: "orders", label: "Orders", permission: "sales.view_salesorder", create: "sales.add_salesorder",
        keywords: "so sales order customer", load: () => import("../modules/sales/Orders"),
        detail: () => import("../modules/sales/OrderForm"),
      },
      {
        path: "leads", label: "Leads", permission: "sales.view_lead", create: "sales.add_lead",
        keywords: "lead enquiry prospect crm", load: () => import("../modules/sales/Leads"),
        detail: () => import("../modules/sales/LeadForm"),
      },
      {
        path: "opportunities", label: "Opportunities", permission: "sales.view_opportunity", create: "sales.add_opportunity",
        keywords: "opportunity pipeline deal crm stage", load: () => import("../modules/sales/Opportunities"),
        detail: () => import("../modules/sales/OpportunityForm"),
      },
      {
        path: "pipeline", label: "Pipeline", permission: "sales.view_opportunity",
        keywords: "pipeline stages weighted value crm forecast", load: () => import("../modules/sales/Pipeline"),
      },
      {
        path: "board", label: "Pipeline board", permission: "sales.view_opportunity",
        keywords: "kanban board opportunities stages crm", load: () => import("../modules/sales/OpportunityBoard"),
      },
      {
        path: "activities", label: "Calls and visits", singular: "call or visit", permission: "sales.view_activity", create: "sales.add_activity",
        keywords: "activity call visit follow-up crm note", load: () => import("../modules/sales/Activities"),
        detail: () => import("../modules/sales/ActivityForm"),
      },
      {
        path: "campaigns", label: "Campaigns", permission: "sales.view_campaign", create: "sales.add_campaign",
        keywords: "campaign exhibition marketing crm", load: () => import("../modules/sales/Campaigns"),
        detail: () => import("../modules/sales/CampaignForm"),
      },
      {
        path: "quotations", label: "Quotations", permission: "sales.view_quotation", create: "sales.add_quotation",
        keywords: "quote offer estimate", load: () => import("../modules/sales/Quotations"),
        detail: () => import("../modules/sales/QuotationForm"),
      },
      {
        path: "deliveries", label: "Deliveries", permission: "sales.view_delivery",
        keywords: "dispatch ship challan returns", load: () => import("../modules/sales/Deliveries"),
        detail: () => import("../modules/sales/DeliveryForm"),
      },
      {
        path: "releases", label: "Third-party releases", permission: "sales.view_thirdpartyrelease",
        keywords: "sgs bureau veritas agency inspection release", load: () => import("../modules/sales/Releases"),
        detail: () => import("../modules/sales/ReleaseForm"),
      },
      {
        path: "invoices", label: "Invoices", permission: "sales.view_invoice", create: "sales.add_invoice",
        keywords: "bill credit note customer", load: () => import("../modules/sales/Invoices"),
        detail: () => import("../modules/sales/InvoiceForm"),
      },
      {
        path: "exports", label: "Export invoices", permission: "sales.view_invoice", singular: "export invoice",
        keywords: "export shipping bill port ebrc realisation fema packing list certificate of origin igst refund",
        load: () => import("../modules/sales/Exports"), detail: () => import("../modules/sales/ExportForm"),
        help: {
          what: "Each posted invoice to a buyer abroad, with its shipping bill, the money the bank realised against it and by when the FEMA period wants the rest home.",
          steps: [
            "Open the export and record the shipping bill customs gave: its number, date and port code. GSTR-1 table 6A reports them.",
            "Print the packing list and the certificate of origin from the deliveries the invoice billed.",
            "As the bank credits the buyer's money, Realise it against the invoice with the eBRC number: the exchange difference is booked on the day applied.",
            "IGST paid on the export moves off the buyer to the refund customs owe as the invoice posts; Claim IGST back moves it where the refund account was named later.",
          ],
        },
      },
      {
        path: "igst-refunds", label: "IGST refund claims", permission: "sales.view_igstrefundclaim",
        create: "sales.add_igstrefundclaim", singular: "IGST refund claim",
        keywords: "igst refund export shipping bill rule 96 customs icegate",
        load: () => import("../modules/sales/IgstRefundClaims"), detail: () => import("../modules/sales/IgstRefundClaimForm"),
        help: {
          what: "The IGST paid on exports, claimed back from customs shipping bill by shipping bill, and the refunds customs paid.",
          steps: [
            "Make a claim and add the shipping bills of exports made on payment of IGST.",
            "Lodge it: it is numbered and each line keeps the IGST its invoice claimed back.",
            "Book each refund customs pay into the bank against its shipping bill; reverse one booked wrong.",
            "Void a claim made in error once no refund stands against it: its shipping bills are free for another.",
          ],
        },
      },
      {
        // RoDTEP and drawback booked on each shipping bill, cleared by the scrip or the money (L37).
        path: "export-incentives", label: "Export incentives", permission: "sales.view_exportincentive",
        create: "sales.add_exportincentive", singular: "export incentive",
        keywords: "rodtep drawback export incentive shipping bill receivable duty remission",
        load: () => import("../modules/sales/ExportIncentives"), detail: () => import("../modules/sales/ExportIncentiveForm"),
        help: {
          what: "RoDTEP and duty drawback on each shipping bill, booked at the rate in force on its date, and what customs credited of each.",
          steps: [
            "Type the shipping bill's FOB and customs exchange rate on the export, then Book an incentive there or here: the rate is read for its tariff line and the receivable booked to income.",
            "RoDTEP is cleared when a scrip credits it (RoDTEP scrips); drawback when customs pay it into the bank (Receive drawback).",
            "What customs never credit is written off back off the income; a receipt or write-off booked wrong is reversed.",
            "Booked wrong, Void it while nothing has cleared it, and book it again.",
          ],
        },
      },
      {
        // The RoDTEP e-scrips, what each credits, sold, spent on duty or lapsed (L37).
        path: "rodtep-scrips", label: "RoDTEP scrips", permission: "sales.view_incentivescrip",
        create: "sales.add_incentivescrip", singular: "RoDTEP scrip",
        keywords: "rodtep scrip escrip icegate ledger sell transfer lapse duty credit",
        load: () => import("../modules/sales/RodtepScrips"), detail: () => import("../modules/sales/RodtepScripForm"),
        help: {
          what: "The RoDTEP e-scrips customs credit in the ICEGATE ledger: the shipping bills each credits, and what became of it.",
          steps: [
            "Make the scrip with its number, date and expiry, and add the shipping bills it credits, each for what customs sanctioned.",
            "Credit it: the scrips held are debited and each bill's RoDTEP receivable cleared.",
            "Sell part of it for money (the difference to its face is a loss or a premium), or pay basic customs duty from it on a bill of entry; what is left after its last day lapses.",
            "A sale booked wrong is reversed; the scrip is voided while nothing stands against it.",
          ],
        },
      },
      {
        path: "claims", label: "Claims", permission: "sales.view_invoice", create: "sales.post_invoice",
        keywords: "claim torn short weight rate dispute deduction quality cost", load: () => import("../modules/sales/Claims"),
        detail: () => import("../modules/sales/ClaimForm"),
      },
      {
        path: "receipts", label: "Money received", singular: "receipt", permission: "accounting.view_payment", create: "accounting.add_payment",
        keywords: "payment receipt cheque collection", load: () => import("../modules/sales/Receipts"),
        detail: () => import("../modules/sales/ReceiptForm"),
      },
      {
        path: "customers", label: "Customers", permission: "core.view_party", create: "core.add_party",
        keywords: "party buyer", load: () => import("../modules/sales/Customers"),
        detail: () => import("../modules/sales/CustomerForm"),
      },
      {
        path: "aging", label: "Receivables by age", permission: "sales.view_invoice",
        keywords: "aging overdue outstanding debtors", load: () => import("../modules/sales/Aging"),
      },
      {
        path: "revenue", label: "Sales report", permission: "sales.view_invoice",
        keywords: "revenue turnover report", load: () => import("../modules/sales/Revenue"),
      },
      {
        path: "margins", label: "Margin", permission: "core.view_management",
        keywords: "margin profit gross contribution by customer product month cost of sales",
        load: () => import("../modules/sales/Margins"),
      },
      {
        path: "call-offs", label: "Call-offs", permission: "sales.view_calloff",
        create: "sales.add_calloff",
        keywords: "schedule release delivery call off", load: () => import("../modules/sales/CallOffs"),
        detail: () => import("../modules/sales/CallOffForm"),
      },
      {
        path: "price-lists", label: "Price lists", permission: "sales.view_pricelist",
        create: "sales.add_pricelist",
        keywords: "price list rate quantity break", load: () => import("../modules/sales/PriceLists"),
        detail: () => import("../modules/sales/PriceListForm"),
      },
      {
        // How an item bills and ships when an order line says nothing (L22, w2-sal).
        path: "item-terms", label: "Billing and shipping by item", singular: "item policy",
        permission: "sales.view_itemsalesterms", create: "sales.add_itemsalesterms",
        keywords: "bill ordered delivered ship complete partial parts item policy", load: () => import("../modules/sales/ItemTerms"),
        detail: () => import("../modules/sales/ItemTermsForm"),
      },
      {
        path: "price-indices", label: "Price indices", permission: "sales.view_priceindex",
        create: "sales.add_priceindex",
        keywords: "polymer index pp price variation", load: () => import("../modules/sales/PriceIndices"),
        detail: () => import("../modules/sales/PriceIndexForm"),
      },
      {
        path: "price-clauses", label: "Price variation clauses", permission: "sales.view_pricevariationclause",
        create: "sales.add_pricevariationclause",
        keywords: "pvc polymer escalation clause", load: () => import("../modules/sales/PriceClauses"),
        detail: () => import("../modules/sales/PriceClauseForm"),
      },
      {
        path: "variation-bills", label: "Price variation bills", permission: "sales.view_pricevariationbill",
        also: ["sales.view_salesorder"],
        keywords: "pvc escalation debit credit polymer", load: () => import("../modules/sales/VariationBills"),
      },
      {
        path: "supplied-items", label: "Material the customer sends", permission: "sales.view_supplieditem",
        create: "sales.add_supplieditem",
        keywords: "job work customer supplied material", load: () => import("../modules/sales/SuppliedItems"),
        detail: () => import("../modules/sales/SuppliedItemForm"),
      },
      {
        path: "recurring", label: "Recurring invoices", permission: "sales.view_recurringinvoice",
        create: "sales.add_recurringinvoice",
        keywords: "rent contract subscription repeat", load: () => import("../modules/sales/RecurringInvoices"),
        detail: () => import("../modules/sales/RecurringInvoiceForm"),
      },
      {
        path: "reminders", label: "Payment reminders", permission: "sales.view_dunningnotice",
        keywords: "dunning overdue reminder statement chase", load: () => import("../modules/sales/Reminders"),
      },
      {
        path: "reminder-levels", label: "Reminder levels", permission: "sales.view_dunninglevel",
        create: "sales.add_dunninglevel",
        keywords: "dunning level template email", load: () => import("../modules/sales/DunningLevels"),
        detail: () => import("../modules/sales/DunningLevelForm"),
      },
      {
        path: "reps", label: "Sales reps", permission: "sales.view_salesrep",
        create: "sales.add_salesrep",
        keywords: "salesman representative commission", load: () => import("../modules/sales/SalesReps"),
        detail: () => import("../modules/sales/SalesRepForm"),
      },
      {
        path: "teams", label: "Sales teams", permission: "sales.view_salesteam",
        create: "sales.add_salesteam",
        keywords: "team leader reps territory", load: () => import("../modules/sales/Teams"),
        detail: () => import("../modules/sales/TeamForm"),
      },
      {
        path: "targets", label: "Sales targets", permission: "sales.view_salestarget",
        create: "sales.add_salestarget",
        keywords: "target quota goal month quarter", load: () => import("../modules/sales/Targets"),
        detail: () => import("../modules/sales/TargetForm"),
      },
      {
        path: "targets-report", label: "Targets against sales", permission: "sales.view_salestarget",
        keywords: "target achieved shortfall rep team", load: () => import("../modules/sales/TargetsReport"),
      },
      {
        path: "commission-plans", label: "Commission plans", permission: "sales.view_commissionplan",
        create: "sales.add_commissionplan",
        keywords: "commission percent basis", load: () => import("../modules/sales/CommissionPlans"),
        detail: () => import("../modules/sales/CommissionPlanForm"),
      },
      {
        path: "commission", label: "Commission", permission: "sales.view_commissionplan",
        keywords: "commission earned rep", load: () => import("../modules/sales/Commission"),
      },
      {
        path: "bad-debts", label: "Bad debts", permission: "sales.view_invoicewriteoff",
        keywords: "write off bad debt recovered", load: () => import("../modules/sales/BadDebt"),
      },
      // w2-sal, part 2: freight terms, brokers, tenders, samples and artwork, CRM basics.
      {
        path: "sales-settings", label: "Sales settings", permission: "sales.view_salessettings",
        keywords: "freight charge samples brokerage commission accounts settings",
        load: () => import("../modules/sales/SalesSettingsList"), detail: () => import("../modules/sales/SalesSettingsForm"),
      },
      {
        path: "broker-schemes", label: "Broker schemes", permission: "sales.view_brokerscheme",
        create: "sales.add_brokerscheme",
        keywords: "broker commission scheme percent per sack",
        load: () => import("../modules/sales/BrokerSchemes"), detail: () => import("../modules/sales/BrokerSchemeForm"),
      },
      {
        path: "broker-commission", label: "Broker commission", permission: "sales.view_brokercommission",
        keywords: "broker commission accrued brokerage taken back",
        load: () => import("../modules/sales/BrokerCommissions"),
      },
      {
        path: "export-proceeds", label: "Export proceeds", permission: "sales.view_exportrealisation",
        keywords: "export proceeds realisation fema overdue ebrc nine months",
        load: () => import("../modules/sales/ExportProceeds"),
      },
      {
        path: "realisation-periods", label: "FEMA realisation periods", permission: "sales.view_realisationperiod",
        create: "sales.add_realisationperiod", singular: "realisation period",
        keywords: "fema realisation period export nine months rbi",
        load: () => import("../modules/sales/RealisationPeriods"), detail: () => import("../modules/sales/RealisationPeriodForm"),
      },
      {
        // RoDTEP and drawback rates by tariff line, as dated data with their source (L37).
        path: "incentive-rates", label: "Export incentive rates", permission: "sales.view_incentiverate",
        create: "sales.add_incentiverate", singular: "export incentive rate",
        keywords: "rodtep drawback rate appendix 4r all industry rate tariff schedule",
        load: () => import("../modules/sales/IncentiveRates"), detail: () => import("../modules/sales/IncentiveRateForm"),
      },
      {
        path: "broker-bills", label: "Broker bills", permission: "sales.view_brokerbill",
        create: "sales.add_brokerbill", singular: "broker bill",
        keywords: "broker bill brokerage tds 194h commission",
        load: () => import("../modules/sales/BrokerBills"), detail: () => import("../modules/sales/BrokerBillForm"),
      },
      {
        path: "tenders", label: "Tenders", permission: "sales.view_tender", create: "sales.add_tender",
        keywords: "tender bid emd earnest money l1 ranking government board",
        load: () => import("../modules/sales/Tenders"), detail: () => import("../modules/sales/TenderForm"),
      },
      {
        path: "artworks", label: "Artwork", permission: "sales.view_artwork", create: "sales.add_artwork",
        keywords: "artwork print design approval proof version customer bag",
        load: () => import("../modules/sales/Artworks"), detail: () => import("../modules/sales/ArtworkForm"),
      },
      {
        // One version of an artwork, opened from its artwork; the list is not offered on its own.
        path: "artwork-versions", label: "Artwork versions", permission: "sales.view_artworkversion", hidden: true,
        create: "sales.add_artworkversion", keywords: "artwork version proof approval",
        load: () => import("../modules/sales/Artworks"), detail: () => import("../modules/sales/ArtworkVersionForm"),
      },
      {
        // Customers' people on the customer portal (apps/portal, w3-portal).
        path: "portal-accounts", label: "Portal accounts", permission: "portal.view_portalaccount",
        create: "portal.add_portalaccount", keywords: "portal customer login account invite web self service",
        load: () => import("../views/PortalAccounts"), detail: () => import("../views/PortalAccountForm"),
        help: {
          what: "Customers' people who sign in to the customer portal at /portal/ to read their own orders, deliveries, invoices and statement, raise a complaint and answer artwork.",
          steps: [
            "New makes an account: the customer, the person and their own email. They are mailed a link to set their password, then set up their phone on their first sign-in.",
            "Close an account when the person leaves the customer, saying why: they are signed out at once. Reopen invites them again.",
            "Reset their phone when they lose it: they are signed out and mailed an invitation to set up the new one.",
            "Each step stays in the account's history, with who took it. An account is never deleted.",
          ],
        },
      },
      {
        // Who agreed to WhatsApp messages (apps/core/whatsapp.py, w3-portal): nothing goes to anyone else.
        path: "whatsapp-opt-ins", label: "WhatsApp opt-ins", permission: "core.view_whatsappoptin",
        create: "core.add_whatsappoptin", keywords: "whatsapp opt-in consent agree permission message mobile stop",
        load: () => import("../views/WhatsAppOptIns"), detail: () => import("../views/WhatsAppOptInForm"),
        help: {
          what: "Each customer contact who agreed to WhatsApp messages: the number, the day, how they agreed and where the proof is. Nothing is sent to anyone else.",
          steps: [
            "New records an opt-in: the contact, their number with its country's code, the day and how they agreed (a signed form, a call, a mail).",
            "Withdraw it on the day they ask for no more messages. A contact who writes STOP on WhatsApp is withdrawn by itself.",
            "An opt-in is never changed or deleted: if they agree again, or on another number, record a new one.",
          ],
        },
      },
      {
        // Every WhatsApp message with how far it got; a failed one is sent again once (w3-portal).
        path: "whatsapp-messages", label: "WhatsApp messages", permission: "core.view_whatsappmessage",
        keywords: "whatsapp message sent delivered read failed resend notification",
        load: () => import("../views/WhatsAppMessages"), detail: () => import("../views/WhatsAppMessageForm"),
        help: {
          what: "The WhatsApp messages the rules sent to customers' people, each with its record, what it said and whether it was delivered and read.",
          steps: [
            "Failed lists those that did not go, with the provider's reason.",
            "Open one and choose Send again: the same words to the same number, once. It is never sent a third time; look at the reason first.",
            "Each message is also shown on the record it is about, under WhatsApp messages.",
          ],
        },
      },
      {
        path: "quotation-templates", label: "Quotation templates", permission: "sales.view_quotationtemplate",
        create: "sales.add_quotationtemplate", keywords: "quotation template offer section note standard",
        load: () => import("../modules/sales/QuotationTemplates"), detail: () => import("../modules/sales/QuotationTemplateForm"),
      },
      {
        path: "activity-plans", label: "Activity plans", permission: "sales.view_activityplan",
        create: "sales.add_activityplan", keywords: "activity plan call visit follow up cadence schedule",
        load: () => import("../modules/sales/ActivityPlans"), detail: () => import("../modules/sales/ActivityPlanForm"),
      },
    ],
  },
  {
    key: "purchasing",
    label: "Purchasing",
    icon: "purchasing",
    screens: [
      {
        path: "unbilled-freight", label: "Freight not yet billed", permission: "purchasing.view_bill",
        also: ["sales.view_delivery", "purchasing.view_purchaseorder"],
        keywords: "freight transporter lr lorry receipt unbilled", load: () => import("../modules/purchasing/UnbilledFreight"),
      },
      {
        path: "orders", label: "Purchase orders", permission: "purchasing.view_purchaseorder", create: "purchasing.add_purchaseorder",
        keywords: "po buy vendor supplier", load: () => import("../modules/purchasing/Orders"),
        detail: () => import("../modules/purchasing/OrderForm"),
      },
      {
        path: "goods-in", label: "Goods in", permission: "purchasing.view_goodsreceipt",
        keywords: "grn receipt receive inward batch", load: () => import("../modules/purchasing/GoodsReceipts"),
        detail: () => import("../modules/purchasing/GoodsReceiptForm"),
      },
      {
        path: "weight-claims", label: "Weight claims", permission: "purchasing.view_weightclaim",
        create: "purchasing.add_weightclaim",
        keywords: "weighbridge shortage short claim transporter supplier", load: () => import("../modules/purchasing/WeightClaims"),
        detail: () => import("../modules/purchasing/WeightClaimForm"),
      },
      {
        // Goods imported, cleared through customs (L21).
        path: "bills-of-entry", label: "Bills of entry", permission: "purchasing.view_billofentry",
        create: "purchasing.add_billofentry", keep: "purchasing.change_billofentry",
        keywords: "import customs duty bcd sws igst be icegate port assessable", load: () => import("../modules/purchasing/BillsOfEntry"),
        detail: () => import("../modules/purchasing/BillOfEntryForm"),
      },
      {
        // Advance Authorisation and EPCG licences with their export obligation (L37).
        path: "licences", label: "Export licences", permission: "purchasing.view_licence",
        create: "purchasing.add_licence", keep: "purchasing.change_licence", singular: "export licence",
        keywords: "advance authorisation epcg licence export obligation dgft eodc duty free import",
        load: () => import("../modules/purchasing/Licences"), detail: () => import("../modules/purchasing/LicenceForm"),
        help: {
          what: "Advance Authorisation and EPCG licences: the duty-free imports made under each and the exports that discharge its obligation.",
          steps: [
            "Enter the licence as DGFT issued it: an Advance Authorisation with its export value and quantity and the inputs it allows; EPCG with the duty saved. The period is read from the rule in force on the day of issue.",
            "Name the licence on each bill of entry clearing goods under it: the duty it did not pay is kept as foregone, and an Advance Authorisation's inputs are held within its caps.",
            "Add each shipping bill filed under it to its exports; the obligation left, and EPCG's first block, are shown here and in Export obligations.",
            "Met, Redeem it with DGFT's discharge certificate; Reopen it if the certificate is withdrawn.",
          ],
        },
      },
      {
        path: "export-obligations", label: "Export obligations", permission: "purchasing.view_licence",
        keywords: "export obligation due advance authorisation epcg first block eodc near end",
        load: () => import("../modules/purchasing/ExportObligations"),
      },
      {
        path: "obligation-rules", label: "Export obligation rules", permission: "purchasing.view_obligationrule",
        create: "purchasing.add_obligationrule", keep: "purchasing.change_obligationrule", singular: "export obligation rule",
        keywords: "export obligation period months epcg multiple first block foreign trade policy",
        load: () => import("../modules/purchasing/ObligationRules"), detail: () => import("../modules/purchasing/ObligationRuleForm"),
      },
      {
        // What a bill of entry takes freight and insurance as when the actuals are not known (CVR 2007 r.10(2)).
        // Loaded unconfirmed: the customs broker confirms them here (L21).
        path: "customs-valuation", label: "Customs valuation defaults", permission: "purchasing.view_customsvaluationdefault",
        create: "purchasing.add_customsvaluationdefault", keep: "purchasing.change_customsvaluationdefault",
        keywords: "customs freight insurance assessable valuation rule 10 cif fob", load: () => import("../modules/purchasing/CustomsValuationDefaults"),
        detail: () => import("../modules/purchasing/CustomsValuationDefaultForm"),
      },
      {
        // Polymer bought on a maker's circular (L16).
        path: "rate-contracts", label: "Rate contracts", permission: "purchasing.view_purchaseratecontract",
        create: "purchasing.add_purchaseratecontract", keep: "purchasing.change_purchaseratecontract",
        keywords: "polymer circular index contract discount", load: () => import("../modules/purchasing/RateContracts"),
        detail: () => import("../modules/purchasing/RateContractForm"),
      },
      {
        path: "rate-differences", label: "Rate-difference notes", permission: "purchasing.view_ratedifferencenote",
        create: "purchasing.add_ratedifferencenote",
        keywords: "polymer circular revised back-dated supplementary debit note", load: () => import("../modules/purchasing/RateDifferences"),
        detail: () => import("../modules/purchasing/RateDifferenceForm"),
      },
      {
        path: "receive-by-scan", label: "Receive by scan", permission: "purchasing.add_goodsreceipt",
        also: ["purchasing.view_purchaseorder", "inventory.view_warehouse"],
        keywords: "scan barcode gate receive purchase order", load: () => import("../modules/purchasing/ReceiveByScan"),
      },
      {
        path: "bills", label: "Bills", permission: "purchasing.view_bill", create: "purchasing.add_bill",
        keywords: "vendor invoice debit note payable", load: () => import("../modules/purchasing/Bills"),
        detail: () => import("../modules/purchasing/BillForm"),
      },
      {
        path: "payments", label: "Money paid", singular: "payment", permission: "accounting.view_payment", create: "accounting.add_payment",
        keywords: "payment disbursement cheque neft vendor", load: () => import("../modules/purchasing/Payments"),
        detail: () => import("../modules/purchasing/PaymentForm"),
      },
      {
        path: "vendors", label: "Vendors", permission: "core.view_party", create: "core.add_party",
        keywords: "supplier party", load: () => import("../modules/purchasing/Vendors"),
        detail: () => import("../modules/purchasing/VendorForm"),
      },
      {
        path: "aging", label: "Payables by age", permission: "purchasing.view_purchaseorder",
        keywords: "aging overdue creditors payable", load: () => import("../modules/purchasing/Aging"),
      },
      {
        path: "requisitions", label: "Requisitions", permission: "purchasing.view_purchaserequisition", create: "purchasing.add_purchaserequisition",
        also: ["purchasing.view_purchaserequisitionline"],
        keywords: "request indent ask approve", load: () => import("../modules/purchasing/Requisitions"),
        detail: () => import("../modules/purchasing/RequisitionForm"),
      },
      {
        path: "to-quote", label: "To quote", permission: "purchasing.add_requestforquotation",
        keywords: "open requisition lines ask quotes rfq", load: () => import("../modules/purchasing/ToQuote"),
      },
      {
        path: "rfqs", label: "Requests for quotation", permission: "purchasing.view_requestforquotation", create: "purchasing.add_requestforquotation",
        also: ["purchasing.view_rfqline", "purchasing.view_rfqinvitation"],
        keywords: "rfq quotation tender compare quotes award", load: () => import("../modules/purchasing/Rfqs"),
        detail: () => import("../modules/purchasing/RfqForm"),
      },
      {
        path: "blanket-orders", label: "Blanket orders", permission: "purchasing.view_blanketorder", create: "purchasing.add_blanketorder",
        also: ["purchasing.view_blanketorderline"],
        keywords: "blanket contract agreement release call off", load: () => import("../modules/purchasing/BlanketOrders"),
        detail: () => import("../modules/purchasing/BlanketOrderForm"),
      },
      {
        path: "vendor-prices", label: "Vendor prices", permission: "purchasing.view_vendorprice", create: "purchasing.add_vendorprice",
        keywords: "agreed price break lead time preferred vendor", load: () => import("../modules/purchasing/VendorPrices"),
        detail: () => import("../modules/purchasing/VendorPriceForm"),
      },
      {
        path: "receiving-tolerances", label: "Receiving tolerances", permission: "purchasing.view_receivingtolerance",
        create: "purchasing.add_receivingtolerance",
        keywords: "tolerance over short excess receipt weight polymer per cent", load: () => import("../modules/purchasing/ReceivingTolerances"),
        detail: () => import("../modules/purchasing/ReceivingToleranceForm"),
      },
      {
        path: "vendor-scorecard", label: "Vendor scorecard", permission: "purchasing.view_purchaseorder",
        keywords: "vendor performance on time fill rate returns lead time late", load: () => import("../modules/purchasing/VendorScorecard"),
        detail: () => import("../modules/purchasing/VendorScorecardDetail"),
      },
      {
        path: "pending-lines", label: "Pending order lines", permission: "purchasing.view_purchaseorder",
        keywords: "pending overdue late open order lines due chase vendor buyer backlog excel", load: () => import("../modules/purchasing/PendingOrderLines"),
      },
      {
        path: "payment-run", label: "Payment run", permission: "purchasing.view_bill", also: ["purchasing.view_purchaseorder"],
        keywords: "payment run due pay vendors proposal bills due by", load: () => import("../modules/purchasing/PaymentRun"),
      },
      {
        path: "billed-not-held", label: "Billed, not held", permission: "purchasing.view_bill", also: ["purchasing.view_purchaseorder"],
        keywords: "billed not held returned debit note missing goods paid for control", load: () => import("../modules/purchasing/BilledNotHeld"),
      },
      {
        path: "draw-consignment", label: "Draw consignment stock", permission: "purchasing.post_bill", also: ["purchasing.view_purchaseorder"],
        keywords: "consignment draw vendor stock ownership bill", load: () => import("../modules/purchasing/DrawConsignment"),
      },
      {
        path: "reorder", label: "What to reorder", permission: "purchasing.view_purchaseorder",
        keywords: "reorder suggestions under minimum level shortfall order", load: () => import("../modules/purchasing/Reorder"),
      },
      {
        path: "reorder-rules", label: "Reorder rules", permission: "purchasing.view_reorderrule", create: "purchasing.add_reorderrule",
        keywords: "minimum maximum reorder level min max", load: () => import("../modules/purchasing/ReorderRules"),
        detail: () => import("../modules/purchasing/ReorderRuleForm"),
      },
      {
        path: "budgets", label: "Budgets", permission: "purchasing.view_budget", create: "purchasing.add_budget",
        keywords: "budget spend committed available", load: () => import("../modules/purchasing/Budgets"),
        detail: () => import("../modules/purchasing/BudgetForm"),
      },
      {
        path: "approval-policies", label: "Purchase approval", singular: "approval policy", permission: "purchasing.view_purchaseapprovalpolicy", create: "purchasing.add_purchaseapprovalpolicy",
        keywords: "approval limit threshold tier sign off", load: () => import("../modules/purchasing/ApprovalPolicies"),
        detail: () => import("../modules/purchasing/ApprovalPolicyForm"),
      },
    ],
  },
  {
    key: "production",
    label: "Production",
    icon: "production",
    screens: [
      {
        path: "plan", label: "Plan", permission: "planning.view_planningrun",
        keywords: "mrp planning run shortage", load: () => import("../modules/production/Plan"),
        detail: () => import("../modules/production/RunForm"),
      },
      {
        path: "planned", label: "Planned orders", permission: "planning.view_plannedorder",
        keywords: "suggestion firm", load: () => import("../modules/production/PlannedOrders"),
      },
      {
        path: "work-orders", label: "Work orders", permission: "manufacturing.view_workorder",
        keywords: "run job production", load: () => import("../modules/production/WorkOrders"),
        detail: () => import("../modules/production/WorkOrderForm"),
      },
      {
        path: "open-jobs", label: "Open orders in production", permission: "manufacturing.view_workorder",
        keywords: "wip job sales order progress stage expected completion late customer",
        load: () => import("../modules/production/OpenJobs"),
      },
      {
        path: "photo-checks", label: "Photo checks", permission: "manufacturing.view_photocheck",
        singular: "photo check", keywords: "photo picture camera tablet station check step evidence",
        load: () => import("../modules/production/PhotoChecks"), detail: () => import("../modules/production/PhotoCheckForm"),
      },
      {
        path: "board", label: "Run board", permission: "manufacturing.view_workorder",
        keywords: "kanban board runs running waiting close", load: () => import("../modules/production/Board"),
      },
      {
        path: "schedule", label: "Machine schedule", permission: "manufacturing.view_workorder",
        keywords: "dispatch loom extruder queue", load: () => import("../modules/production/Schedule"),
      },
      {
        path: "gantt", label: "Machine Gantt", permission: "manufacturing.view_workorder",
        keywords: "gantt timeline machines bars schedule", load: () => import("../modules/production/Gantt"),
      },
      {
        path: "issues", label: "Material issues", permission: "manufacturing.view_materialissue",
        create: "manufacturing.add_materialissue", also: ["manufacturing.view_workorder"],
        keywords: "issue material to run return store consume", load: () => import("../modules/floor/Issues"),
        detail: () => import("../modules/floor/IssueForm"),
      },
      {
        path: "output", label: "Output", singular: "production entry", permission: "manufacturing.view_productionentry",
        create: "manufacturing.add_productionentry", also: ["manufacturing.view_workorder"],
        keywords: "production entry made good scrap", load: () => import("../modules/floor/Entries"),
        detail: () => import("../modules/floor/EntryForm"),
      },
      {
        path: "time", label: "Time booked", singular: "time booking", permission: "manufacturing.view_timebooking",
        create: "manufacturing.add_timebooking", also: ["manufacturing.view_workorderoperation"],
        keywords: "hours minutes labour machine booking", load: () => import("../modules/floor/Bookings"),
        detail: () => import("../modules/floor/BookingForm"),
      },
      {
        path: "bales", label: "Bales", permission: "manufacturing.view_bale",
        keywords: "bale packed bundle dispatch", load: () => import("../modules/floor/Bales"),
        detail: () => import("../modules/floor/BaleForm"),
      },
      {
        path: "rolls", label: "Fabric rolls", permission: "manufacturing.view_fabricroll",
        keywords: "roll loom gsm metres weight", load: () => import("../modules/floor/Rolls"),
      },
      {
        path: "fabric-metres", label: "Fabric in metres", permission: "manufacturing.view_fabricroll",
        also: ["inventory.view_item", "inventory.view_warehouse"],
        keywords: "metres cutting table rolls shelf length", load: () => import("../modules/floor/FabricMetres"),
      },
      {
        path: "rebatches", label: "Rebatches", permission: "manufacturing.view_rebatch",
        keywords: "split join merge batch lot", load: () => import("../modules/floor/Rebatches"),
        detail: () => import("../modules/floor/RebatchForm"),
      },
      {
        path: "operator-yield", label: "Operator yield", permission: "manufacturing.view_timebooking",
        also: ["manufacturing.view_workcentre"],
        keywords: "operator performance people productivity", load: () => import("../modules/floor/OperatorYield"),
      },
      {
        path: "scrap", label: "Scrap by reason", permission: "manufacturing.view_workorder",
        keywords: "scrap waste reason step", load: () => import("../modules/floor/ScrapReport"),
      },
      {
        path: "promise", label: "When can we promise?", permission: "planning.view_plannedorder",
        also: ["inventory.view_warehouse"],
        keywords: "atp ctp delivery date available to promise", load: () => import("../modules/production/WhenCanWePromise"),
      },
      {
        path: "shipment-history", label: "Shipment history", singular: "month shipped", permission: "planning.view_shipmenthistory",
        create: "planning.add_shipmenthistory",
        keywords: "shipment history old system months forecast import", load: () => import("../modules/planning/ShipmentHistory"),
        detail: () => import("../modules/planning/ShipmentHistoryForm"),
      },
      {
        path: "forecasts", label: "Forecasts", permission: "planning.view_forecast", create: "planning.add_forecast",
        keywords: "demand expected sales", load: () => import("../modules/production/Forecasts"),
        detail: () => import("../modules/production/ForecastForm"),
      },
      {
        path: "forecast-from-history", label: "Forecast from history", permission: "planning.view_forecast",
        also: ["inventory.view_warehouse"],
        keywords: "seasonal statistical propose backtest", load: () => import("../modules/production/Propose"),
      },
      {
        path: "master-schedule", label: "Master schedule", permission: "planning.view_masterscheduleentry",
        create: "planning.add_masterscheduleentry",
        keywords: "mps build ahead season campaign", load: () => import("../modules/production/MasterSchedule"),
        detail: () => import("../modules/production/MasterScheduleForm"),
      },
      {
        path: "planning-settings", label: "Planning settings", permission: "planning.view_planningsettings",
        keep: "planning.change_planningsettings",
        keywords: "horizon fence lead time requisition", load: () => import("../modules/production/PlanningSettingsList"),
        detail: () => import("../modules/production/PlanningSettingsForm"),
      },
      {
        path: "plan-actions", label: "What the plan says to do", permission: "planning.view_planningaction",
        keywords: "expedite defer cancel reschedule exception", load: () => import("../modules/production/PlanningActions"),
      },
      {
        path: "planned-for", label: "What planned orders are for", permission: "planning.view_planneddemand",
        keywords: "pegging demand where used", load: () => import("../modules/production/PlannedDemands"),
      },
      {
        path: "levels", label: "Explosion levels", permission: "planning.view_plannedorder",
        keywords: "low level code bom level cycle", load: () => import("../modules/production/Levels"),
      },
      {
        path: "uncovered", label: "Orders nobody is making", permission: "manufacturing.view_workorder",
        keywords: "uncovered demand customer line no run planner morning", load: () => import("../modules/production/Uncovered"),
      },
      {
        path: "forecast-coverage", label: "Forecast against orders", permission: "planning.view_forecast",
        also: ["inventory.view_item", "inventory.view_warehouse"],
        keywords: "forecast accuracy consumed orders period", load: () => import("../modules/production/ForecastCoverage"),
      },
      {
        path: "step-counts", label: "Step counts", permission: "manufacturing.view_operationreport",
        create: "manufacturing.add_operationreport",
        keywords: "operation report step output count", load: () => import("../modules/floor/StepCounts"),
        detail: () => import("../modules/floor/StepCountForm"),
      },
      {
        path: "station-report", label: "Station morning report", permission: "manufacturing.view_loomstation",
        keywords: "8 am morning loom rolls exceptions", load: () => import("../modules/floor/StationReport"),
      },
      {
        path: "profitability", label: "Order profitability", permission: "manufacturing.view_costsheet",
        also: ["sales.view_salesorder", "sales.view_salesorderline"],
        keywords: "margin quote actual cost order", load: () => import("../modules/floor/Profitability"),
      },
      {
        path: "still-out", label: "Job work still out", permission: "manufacturing.view_jobworkchallan",
        keywords: "job worker challan due back overdue outside itc-04", load: () => import("../modules/production/StillOut"),
      },
      {
        path: "routes", label: "Transfer routes", permission: "planning.view_transferroute", create: "planning.add_transferroute",
        keywords: "branch depot restock", load: () => import("../modules/production/Routes"),
        detail: () => import("../modules/production/RouteForm"),
      },
    ],
  },
  {
    key: "making",
    label: "How it's made",
    icon: "making",
    screens: [
      {
        path: "manufacturing-settings", label: "Manufacturing settings", permission: "manufacturing.view_manufacturingsettings",
        keep: "manufacturing.change_manufacturingsettings",
        keywords: "wip work in progress variance scrap revaluation accounts", load: () => import("../modules/making/ManufacturingSettingsList"),
        detail: () => import("../modules/making/ManufacturingSettingsForm"),
      },
      {
        path: "boms", label: "Bills of materials", permission: "manufacturing.view_billofmaterials",
        create: "manufacturing.add_billofmaterials",
        keywords: "bom recipe formula inputs components", load: () => import("../modules/making/Boms"),
        detail: () => import("../modules/making/BomForm"),
      },
      {
        path: "change-orders", label: "BOM change orders", permission: "manufacturing.view_bomchangeorder",
        keywords: "eco engineering change recipe version effective", load: () => import("../modules/making/ChangeOrders"),
        detail: () => import("../modules/making/ChangeOrderForm"),
      },
      {
        path: "routings", label: "Routings", permission: "manufacturing.view_routing",
        create: "manufacturing.add_routing",
        keywords: "steps operations process route", load: () => import("../modules/making/Routings"),
        detail: () => import("../modules/making/RoutingForm"),
      },
      {
        path: "routing-steps", label: "Routing steps", permission: "manufacturing.view_routingoperation",
        singular: "routing step", keywords: "step instructions photo checks station operator",
        load: () => import("../modules/making/RoutingSteps"), detail: () => import("../modules/making/RoutingStepForm"),
      },
      {
        path: "work-centres", label: "Work centres", permission: "manufacturing.view_workcentre",
        create: "manufacturing.add_workcentre",
        keywords: "bank looms extruders capacity rates cost an hour", load: () => import("../modules/making/WorkCentres"),
        detail: () => import("../modules/making/WorkCentreForm"),
      },
      {
        path: "machines", label: "Machines", permission: "manufacturing.view_machine",
        create: "manufacturing.add_machine",
        keywords: "loom extruder press capability width", load: () => import("../modules/making/Machines"),
        detail: () => import("../modules/making/MachineForm"),
      },
      {
        path: "shifts", label: "Shifts", permission: "manufacturing.view_shift",
        create: "manufacturing.add_shift",
        keywords: "hours day night", load: () => import("../modules/making/Shifts"),
        detail: () => import("../modules/making/ShiftForm"),
      },
      {
        path: "crews", label: "Crews", permission: "manufacturing.view_crewassignment",
        create: "manufacturing.add_crewassignment",
        also: ["hr.view_employee"],
        keywords: "manning operators who shift bank", load: () => import("../modules/making/Crews"),
        detail: () => import("../modules/making/CrewForm"),
      },
      {
        path: "crew-on-a-day", label: "Crew on a day", permission: "manufacturing.view_crewassignment",
        also: ["manufacturing.view_workcentre"],
        keywords: "manning heads leave machines crewed minutes shift", load: () => import("../modules/making/CrewOnADay"),
      },
      {
        path: "tools", label: "Tools", permission: "manufacturing.view_tool",
        create: "manufacturing.add_tool",
        keywords: "cylinder die reed screen wear life", load: () => import("../modules/making/Tools"),
        detail: () => import("../modules/making/ToolForm"),
      },
      {
        path: "re-engravings", label: "Re-engravings", permission: "manufacturing.view_toolrenewal",
        create: "manufacturing.add_toolrenewal", singular: "re-engraving",
        keywords: "cylinder re-engrave engraver rechrome life again", load: () => import("../modules/making/ToolRenewals"),
        detail: () => import("../modules/making/ToolRenewalForm"),
      },
      {
        path: "wearing-out", label: "Tools wearing out", permission: "manufacturing.view_tool",
        keywords: "cylinder die reed screen life worn engrave due", load: () => import("../modules/making/WearingOut"),
      },
      {
        path: "setup-families", label: "Setup families", permission: "manufacturing.view_setupfamily",
        create: "manufacturing.add_setupfamily",
        keywords: "changeover colour family", load: () => import("../modules/making/SetupFamilies"),
        detail: () => import("../modules/making/SetupFamilyForm"),
      },
      {
        path: "changeovers", label: "Changeover rules", permission: "manufacturing.view_changeoverrule",
        create: "manufacturing.add_changeoverrule",
        keywords: "changeover setup minutes purge", load: () => import("../modules/making/ChangeoverRules"),
        detail: () => import("../modules/making/ChangeoverRuleForm"),
      },
      {
        path: "scrap-reasons", label: "Scrap reasons", permission: "manufacturing.view_scrapreason",
        create: "manufacturing.add_scrapreason",
        keywords: "waste why", load: () => import("../modules/making/ScrapReasons"),
        detail: () => import("../modules/making/ScrapReasonForm"),
      },
      {
        path: "stoppage-reasons", label: "Stoppage reasons", permission: "manufacturing.view_downtimereason",
        create: "manufacturing.add_downtimereason",
        keywords: "downtime breakdown why", load: () => import("../modules/making/DowntimeReasons"),
        detail: () => import("../modules/making/DowntimeReasonForm"),
      },
      {
        path: "cost-sheets", label: "Cost sheets", permission: "manufacturing.view_costsheet",
        create: "manufacturing.add_costsheet",
        keywords: "costing quotation price sack cost", load: () => import("../modules/making/CostSheets"),
        detail: () => import("../modules/making/CostSheetForm"),
      },
      {
        path: "bags", label: "Bag specifications", permission: "manufacturing.view_bagspecification",
        create: "manufacturing.add_bagspecification",
        keywords: "sack bag size print lamination specification", load: () => import("../modules/making/BagSpecs"),
        detail: () => import("../modules/making/BagSpecForm"),
      },
      {
        path: "fabrics", label: "Fabric specifications", permission: "manufacturing.view_fabricspecification",
        create: "manufacturing.add_fabricspecification",
        keywords: "fabric mesh gsm weave specification", load: () => import("../modules/making/FabricSpecs"),
        detail: () => import("../modules/making/FabricSpecForm"),
      },
      {
        path: "tapes", label: "Tape specifications", permission: "manufacturing.view_tapespecification",
        create: "manufacturing.add_tapespecification",
        keywords: "tape denier blend filler specification", load: () => import("../modules/making/TapeSpecs"),
        detail: () => import("../modules/making/TapeSpecForm"),
      },
      {
        path: "films", label: "Film specifications", permission: "manufacturing.view_filmspecification",
        create: "manufacturing.add_filmspecification",
        keywords: "film liner micron blown", load: () => import("../modules/making/FilmSpecs"),
        detail: () => import("../modules/making/FilmSpecForm"),
      },
      {
        path: "liners", label: "Liner specifications", permission: "manufacturing.view_linerspecification",
        create: "manufacturing.add_linerspecification",
        keywords: "liner cut seal", load: () => import("../modules/making/LinerSpecs"),
        detail: () => import("../modules/making/LinerSpecForm"),
      },
      {
        path: "designs", label: "Print designs", permission: "manufacturing.view_printdesign",
        create: "manufacturing.add_printdesign",
        keywords: "artwork print design cylinder colours", load: () => import("../modules/making/PrintDesigns"),
        detail: () => import("../modules/making/PrintDesignForm"),
      },
      {
        path: "material-rates", label: "Material rates", permission: "manufacturing.view_materialrate",
        create: "manufacturing.add_materialrate",
        keywords: "polymer price rate sheet quotation", load: () => import("../modules/making/MaterialRates"),
        detail: () => import("../modules/making/MaterialRateForm"),
      },
      {
        path: "stage-rates", label: "Conversion rates", permission: "manufacturing.view_stagerate",
        create: "manufacturing.add_stagerate",
        keywords: "conversion cost rate stage quotation", load: () => import("../modules/making/StageRates"),
        detail: () => import("../modules/making/StageRateForm"),
      },
      {
        path: "quote-policies", label: "Quotation policy", permission: "manufacturing.view_quotepolicy",
        create: "manufacturing.add_quotepolicy",
        keywords: "overhead margin quotation", load: () => import("../modules/making/QuotePolicies"),
        detail: () => import("../modules/making/QuotePolicyForm"),
      },
      {
        path: "cost-versions", label: "Standard costs", permission: "manufacturing.view_costversion",
        create: "manufacturing.add_costversion",
        also: ["manufacturing.view_standardcost"],
        keywords: "standard cost version roll up revalue", load: () => import("../modules/making/CostVersions"),
        detail: () => import("../modules/making/CostVersionForm"),
      },
      {
        path: "why-it-costs", label: "Why it costs that", permission: "manufacturing.view_costversion",
        also: ["manufacturing.view_standardcost", "inventory.view_item"],
        keywords: "cost breakdown explain share component standard", load: () => import("../modules/making/WhyItCosts"),
      },
    ],
  },
  {
    key: "plant",
    label: "Plant",
    icon: "plant",
    screens: [
      {
        path: "morning", label: "The plant yesterday", permission: "core.view_management",
        keywords: "managing director owner morning dispatch tonnes billed cash bank collections overdue late margin",
        load: () => import("../modules/plant/Morning"),
      },
      {
        path: "daily", label: "Yesterday's production", permission: "manufacturing.view_productionentry",
        also: ["manufacturing.view_workcentre"],
        keywords: "daily production report tonnes wastage kwh per kg morning yesterday section",
        load: () => import("../modules/plant/DailyProduction"),
      },
      {
        path: "against-target", label: "Yesterday against target", permission: "manufacturing.view_productionentry",
        also: ["manufacturing.view_workcentre"],
        keywords: "target norm machine shift operator attainment waste masterbatch regrind good bad day",
        load: () => import("../modules/plant/AgainstTarget"),
      },
      {
        path: "wastage", label: "Wastage by stage", permission: "manufacturing.view_productionentry",
        also: ["manufacturing.view_workcentre"],
        keywords: "waste wastage stage norm extrusion weaving lamination bopp conversion loss kg value",
        load: () => import("../modules/plant/StageWastage"),
      },
      {
        path: "targets", label: "Production targets", permission: "manufacturing.view_productiontarget",
        create: "manufacturing.add_productiontarget", singular: "target",
        keywords: "target machine shift rated output plan", load: () => import("../modules/plant/Targets"),
        detail: () => import("../modules/plant/TargetForm"),
      },
      {
        path: "losses", label: "Machine effectiveness", permission: "manufacturing.view_workcentre",
        keywords: "oee availability performance quality losses productivity", load: () => import("../modules/plant/Losses"),
      },
      {
        path: "hours-lost", label: "Where the hours went", permission: "manufacturing.view_downtime",
        keywords: "downtime reasons pareto stoppages", load: () => import("../modules/plant/HoursLost"),
      },
      {
        path: "stoppages", label: "Stoppages", permission: "manufacturing.view_downtime", create: "manufacturing.add_downtime",
        keywords: "downtime breakdown stop", load: () => import("../modules/plant/Stoppages"),
        detail: () => import("../modules/plant/StoppageForm"),
      },
      {
        path: "calendar", label: "Maintenance calendar", permission: "manufacturing.view_maintenancejob",
        also: ["manufacturing.view_maintenanceschedule"],
        keywords: "calendar month maintenance due jobs service", load: () => import("../modules/plant/Calendar"),
      },
      {
        path: "due", label: "Maintenance due", permission: "manufacturing.view_maintenanceschedule",
        keywords: "preventive service overdue", load: () => import("../modules/plant/Due"),
      },
      {
        path: "critical-spares", label: "Critical spares", permission: "manufacturing.view_machineposition",
        also: ["inventory.view_item"],
        keywords: "critical spares positions bearing life keep in stock", load: () => import("../modules/plant/CriticalSpares"),
      },
      {
        path: "jobs", label: "Maintenance jobs", permission: "manufacturing.view_maintenancejob", create: "manufacturing.add_maintenancejob",
        keywords: "repair breakdown fitter spares work order", load: () => import("../modules/plant/Jobs"),
        detail: () => import("../modules/plant/JobForm"),
      },
      {
        path: "schedules", label: "Maintenance schedules", permission: "manufacturing.view_maintenanceschedule",
        create: "manufacturing.add_maintenanceschedule",
        keywords: "preventive routine running hours calendar", load: () => import("../modules/plant/Schedules"),
        detail: () => import("../modules/plant/ScheduleForm"),
      },
      {
        path: "faults", label: "Faults reported", permission: "manufacturing.view_maintenancerequest",
        create: "manufacturing.add_maintenancerequest", singular: "fault report",
        keywords: "fault report request operator station breakdown noise repair maintenance request",
        load: () => import("../modules/plant/MaintenanceRequests"), detail: () => import("../modules/plant/MaintenanceRequestForm"),
      },
      {
        path: "equipment", label: "Equipment register", permission: "manufacturing.view_equipment",
        create: "manufacturing.add_equipment", singular: "equipment",
        keywords: "equipment register asset serial maker vendor warranty manual invoice compressor chiller",
        load: () => import("../modules/plant/EquipmentList"), detail: () => import("../modules/plant/EquipmentForm"),
      },
      {
        path: "warranties", label: "Warranties ending", permission: "manufacturing.view_equipment",
        keywords: "warranty ending expiring vendor claim equipment", load: () => import("../modules/plant/WarrantiesEnding"),
      },
      {
        path: "breakdowns", label: "Breakdowns", permission: "manufacturing.view_maintenancejob",
        keywords: "reliability mtbf mttr failures", load: () => import("../modules/plant/Reliability"),
      },
      {
        path: "energy", label: "Electricity", permission: "manufacturing.view_energymeter",
        keywords: "kwh power energy idle units", load: () => import("../modules/plant/Energy"),
      },
      {
        path: "machine-counters", label: "Machine counters", permission: "manufacturing.view_counterreading",
        keywords: "counter picks extruder kg bridge automatic last reading", load: () => import("../modules/plant/MachineCounters"),
      },
      {
        path: "counter-readings", label: "Counter readings", permission: "manufacturing.view_counterreading",
        create: "manufacturing.change_counterreading", singular: "counter reset",
        keywords: "counter picks extruder reset replaced void", load: () => import("../modules/plant/CounterReadings"),
        detail: () => import("../modules/plant/CounterReadingForm"),
      },
      {
        path: "idle-energy", label: "Electricity with nothing booked", permission: "manufacturing.view_energymeter",
        keywords: "idle kwh units power waste stoppage left running", load: () => import("../modules/plant/IdleEnergy"),
      },
      {
        path: "readings", label: "Meter readings", permission: "manufacturing.view_meterreading", create: "manufacturing.add_meterreading",
        keywords: "electricity meter reading kwh", load: () => import("../modules/plant/Readings"),
        detail: () => import("../modules/plant/ReadingForm"),
      },
      {
        path: "meters", label: "Energy meters", permission: "manufacturing.view_energymeter", create: "manufacturing.add_energymeter",
        keywords: "electricity meter", load: () => import("../modules/plant/Meters"),
        detail: () => import("../modules/plant/MeterForm"),
      },
      {
        path: "tariffs", label: "Electricity tariffs", permission: "manufacturing.view_energytariff", create: "manufacturing.add_energytariff",
        keywords: "rate per unit kwh", load: () => import("../modules/plant/Tariffs"),
        detail: () => import("../modules/plant/TariffForm"),
      },
    ],
  },
  {
    key: "quality",
    label: "Quality",
    icon: "quality",
    screens: [
      {
        path: "inspections", label: "Inspections", permission: "quality.view_inspection", create: "quality.add_inspection",
        keywords: "qc test batch release hold", load: () => import("../modules/quality/Inspections"),
        detail: () => import("../modules/quality/InspectionForm"),
      },
      {
        // What waits for the Quality Manager: failures under an advisory plan (RISKS.md, decision 22).
        path: "awaiting-decision", label: "Awaiting decision", permission: "quality.decide_inspection",
        keywords: "advisory failure concession rework reject held decide overdue",
        load: () => import("../modules/quality/Awaiting"),
      },
      {
        path: "supplier-certificates", label: "Supplier certificates", permission: "quality.view_suppliercertificate",
        create: "quality.add_suppliercertificate",
        keywords: "coa certificate of analysis polymer mfi supplier incoming",
        load: () => import("../modules/quality/SupplierCertificates"),
        detail: () => import("../modules/quality/SupplierCertificateForm"),
      },
      {
        path: "batch-status", label: "Batch status", permission: "quality.view_inspection", also: ["inventory.view_lot"],
        keywords: "released held lot status", load: () => import("../modules/quality/BatchStatus"),
      },
      {
        path: "alerts", label: "Quality alerts", permission: "manufacturing.view_qualityalert", create: "manufacturing.add_qualityalert",
        also: ["manufacturing.view_correctiveaction"],
        keywords: "alert nonconformance defect found floor hold", load: () => import("../modules/quality/Alerts"),
        detail: () => import("../modules/quality/AlertForm"),
      },
      {
        path: "complaints", label: "Complaints", permission: "manufacturing.view_complaint", create: "manufacturing.add_complaint",
        keywords: "customer complaint capa corrective action", load: () => import("../modules/quality/Complaints"),
        detail: () => import("../modules/quality/ComplaintForm"),
      },
      {
        path: "certificates", label: "Test certificates", permission: "manufacturing.view_testcertificate",
        create: "manufacturing.add_testcertificate", also: ["sales.view_delivery"],
        keywords: "test certificate coa shipment", load: () => import("../modules/quality/Certificates"),
        detail: () => import("../modules/quality/CertificateForm"),
      },
      {
        path: "control-chart", label: "Control chart", permission: "quality.view_inspection",
        also: ["quality.view_inspectionplan", "quality.view_characteristic"],
        keywords: "spc xbar capability cpk", load: () => import("../modules/quality/Spc"),
      },
      {
        path: "sampling", label: "Sampling", permission: "quality.view_inspection",
        keywords: "aql iso 2859 sample size", load: () => import("../modules/quality/Sampling"),
      },
      {
        path: "isi-markings", label: "ISI marking register", permission: "quality.view_isimarking",
        create: "quality.add_isimarking", singular: "marking",
        keywords: "bis isi mark marking register licence lot bags", load: () => import("../modules/quality/IsiMarkings"),
        detail: () => import("../modules/quality/IsiMarkingForm"),
      },
      {
        path: "bis-due", label: "BIS tests due", permission: "quality.view_bistest",
        keywords: "bis isi scheme testing due overdue frequency", load: () => import("../modules/quality/BisDue"),
      },
      {
        path: "bis-records", label: "BIS inspection records", permission: "quality.view_isimarking",
        keywords: "bis isi inspection officer records register excel marking fee", load: () => import("../modules/quality/BisRecords"),
      },
      {
        path: "bis-licences", label: "BIS licences", permission: "quality.view_bislicence", create: "quality.add_bislicence",
        singular: "licence", keywords: "bis isi licence cm/l standard is 14968", load: () => import("../modules/quality/BisLicences"),
        detail: () => import("../modules/quality/BisLicenceForm"),
      },
      {
        path: "bis-tests", label: "BIS scheme of testing", permission: "quality.view_bistest", create: "quality.add_bistest",
        singular: "test", keywords: "bis scheme testing frequency clause", load: () => import("../modules/quality/BisTests"),
        detail: () => import("../modules/quality/BisTestForm"),
      },
      {
        path: "plans", label: "Inspection plans", permission: "quality.view_inspectionplan", create: "quality.add_inspectionplan",
        keywords: "limits specification tests", load: () => import("../modules/quality/Plans"),
        detail: () => import("../modules/quality/PlanForm"),
      },
      {
        path: "characteristics", label: "Characteristics", permission: "quality.view_characteristic",
        create: "quality.add_characteristic",
        keywords: "tenacity gsm mfi elongation", load: () => import("../modules/quality/Characteristics"),
        detail: () => import("../modules/quality/CharacteristicForm"),
      },
      {
        path: "calibration-due", label: "Calibration due", permission: "quality.view_instrument",
        keywords: "overdue instruments gauges", load: () => import("../modules/quality/CalibrationDue"),
      },
      {
        path: "instruments", label: "Instruments", permission: "quality.view_instrument", create: "quality.add_instrument",
        keywords: "scale tester gauge", load: () => import("../modules/quality/Instruments"),
        detail: () => import("../modules/quality/InstrumentForm"),
      },
      {
        path: "calibrations", label: "Calibrations", permission: "quality.view_calibration", create: "quality.add_calibration",
        keywords: "certificate standard", load: () => import("../modules/quality/Calibrations"),
        detail: () => import("../modules/quality/CalibrationForm"),
      },
      {
        path: "quality-settings", label: "Quality settings", permission: "quality.view_qualitysettings",
        keep: "quality.change_qualitysettings",
        keywords: "concession second person segregation", load: () => import("../modules/quality/QualitySettingsList"),
        detail: () => import("../modules/quality/QualitySettingsForm"),
      },
    ],
  },
  {
    key: "accounts",
    label: "Accounts",
    icon: "accounts",
    screens: [
      {
        // The list reads the chart; each account opens on its ledger, which
        // is the books and takes the right to read journal entries. One is
        // made at chart/new and changed at chart/:id/edit, each by whoever
        // the server lets add or change one.
        path: "chart", label: "Chart of accounts", singular: "account", permission: "accounting.view_account",
        also: ["accounting.view_journalentry"], create: "accounting.add_account",
        keywords: "ledger account gl", load: () => import("../modules/accounts/Chart"),
        detail: () => import("../modules/accounts/Account"),
        edit: () => import("../modules/accounts/AccountForm"),
      },
      {
        // Every role reads cost centres to name one on a line; only whoever
        // keeps them is offered the list (a rep was offered the books' tab).
        path: "cost-centres", label: "Cost centres", permission: "accounting.view_costcentre",
        keep: "accounting.change_costcentre", create: "accounting.add_costcentre",
        keywords: "cost centre analytic department shed line", load: () => import("../modules/accounts/CostCentres"),
        detail: () => import("../modules/accounts/CostCentreForm"),
      },
      {
        path: "costs-by-centre", label: "Costs by centre", permission: "accounting.view_journalentry",
        also: ["accounting.view_costcentre"],
        keywords: "cost centre expenses analytic report", load: () => import("../modules/accounts/CostsByCentre"),
      },
      {
        path: "journals", label: "Journal entries", permission: "accounting.view_journalentry", create: "accounting.add_journalentry",
        keywords: "journal voucher jv", load: () => import("../modules/accounts/Journals"),
        detail: () => import("../modules/accounts/JournalForm"),
      },
      {
        path: "recurring-journals", label: "Recurring journals", permission: "accounting.view_recurringjournal",
        create: "accounting.add_recurringjournal", also: ["accounting.view_recurringjournalline"],
        keywords: "recurring journal schedule accrual rent provision monthly entry", load: () => import("../modules/accounts/RecurringJournals"),
        detail: () => import("../modules/accounts/RecurringJournalForm"),
      },
      {
        path: "prepaids", label: "Prepaid and deferred", singular: "prepaid or deferred schedule", permission: "accounting.view_prepaidschedule",
        create: "accounting.add_prepaidschedule", also: ["accounting.view_prepaidrelease"],
        keywords: "prepaid deferred insurance amc premium amortise release monthly", load: () => import("../modules/accounts/Prepaids"),
        detail: () => import("../modules/accounts/PrepaidForm"),
      },
      {
        path: "cheques", label: "Cheques held", permission: "accounting.view_payment",
        keywords: "pdc post-dated cheque register deposit bounce held", load: () => import("../modules/accounts/Cheques"),
      },
      {
        path: "vendor-files", label: "Vendor bank files", singular: "vendor bank file", permission: "accounting.view_vendortransferfile",
        create: "accounting.add_vendortransferfile", also: ["accounting.view_vendortransfer"],
        keywords: "bank file bulk upload neft rtgs vendor payment transfer returned", load: () => import("../modules/money/VendorFiles"),
        detail: () => import("../modules/money/VendorFileForm"),
        help: {
          what: "Vendor payments by bank file: draft payments out written in the bank's bulk-upload layout, NEFT or RTGS, each paid to the vendor's confirmed bank account.",
          steps: [
            "Enter each payment as a draft under Money paid, by transfer, from the bank account the file is uploaded to; give that account its number at the bank on the chart.",
            "New picks the drafts, the mode and the value date. A vendor whose account is not confirmed, or an RTGS row under 2,00,000, is refused before anything is written.",
            "Download the CSV, upload it to the bank, and mark the file sent on the value date: every payment on it posts then. Apply each to its bills after.",
            "A file not yet sent is deleted to change it; its payments are drafts again.",
            "A transfer the bank sends back is returned on the file: its payment is voided that day, the bank's charges booked, and the bills it paid read owed again.",
          ],
        },
      },
      {
        path: "bank-rules", label: "Bank rules", permission: "accounting.view_bankrule", create: "accounting.add_bankrule",
        keywords: "bank reconciliation rule narration charges interest match propose", load: () => import("../modules/accounts/BankRules"),
        detail: () => import("../modules/accounts/BankRuleForm"),
      },
      {
        path: "balance-confirmations", label: "Balance confirmations", singular: "balance confirmation run",
        permission: "accounting.view_balanceconfirmationrun", create: "accounting.add_balanceconfirmationrun",
        also: ["accounting.view_balanceconfirmation"],
        keywords: "balance confirmation letter audit circularisation vendor customer ledger agree reply",
        load: () => import("../modules/accounts/ConfirmationRuns"), detail: () => import("../modules/accounts/ConfirmationRunForm"),
        help: {
          what: "Balance confirmations: each customer or vendor asked to confirm their balance with us at the close of a day, as the auditors ask.",
          steps: [
            "New takes the day and the side: customers or vendors. Its day and side are fixed once made.",
            "Write to every party with a balance, or to one party at a time. Each letter keeps the balance and the open documents behind it as they stood that day.",
            "Open a letter to print it or email it, and to record their reply: agreed, or differs with their figure and their list of items.",
            "A reply is weighed against the balance the letter told, whatever is posted back into the day later.",
          ],
        },
      },
      {
        path: "confirmation-letters", label: "Confirmation letters", singular: "confirmation letter",
        permission: "accounting.view_balanceconfirmation", also: ["accounting.view_replyitem"],
        keywords: "balance confirmation letter reply agreed differs", load: () => import("../modules/accounts/ConfirmationLetters"),
        detail: () => import("../modules/accounts/ConfirmationForm"),
        help: {
          what: "Every balance confirmation letter, whichever run, with how the party answered.",
          steps: [
            "Open a letter for its PDF, to email it, or to record the reply.",
            "Where they differ, add each item of their list; clear each as it is dealt with, saying what was done.",
            "A reply recorded by mistake is withdrawn, once no item of it is cleared; a cleared item is un-cleared the same way.",
          ],
        },
      },
      {
        path: "confirmation-differences", label: "Differences to clear", permission: "accounting.view_balanceconfirmation",
        keywords: "balance confirmation difference reconcile clear items", load: () => import("../modules/accounts/ConfirmationDifferences"),
        help: {
          what: "What the replies that differ leave to clear: each item of theirs not yet dealt with, and what their items do not explain.",
          steps: ["Open the letter to add their items or clear one; the list empties as each is cleared."],
        },
      },
      {
        path: "periods", label: "Accounting periods", permission: "accounting.view_accountingperiod",
        create: "accounting.add_accountingperiod",
        keywords: "period close month lock books closed reopen", load: () => import("../modules/accounts/Periods"),
        detail: () => import("../modules/accounts/PeriodForm"),
      },
      {
        path: "budgets", label: "Budgets", permission: "accounting.view_budget", create: "accounting.add_budget",
        also: ["accounting.view_budgetline"],
        keywords: "budget plan spend target variance", load: () => import("../modules/accounts/Budgets"),
        detail: () => import("../modules/accounts/BudgetForm"),
      },
      {
        path: "budget-report", label: "Budget against the books", permission: "accounting.view_journalentry",
        also: ["accounting.view_budget"],
        keywords: "budget actual variance report", load: () => import("../modules/accounts/BudgetReport"),
      },
      {
        path: "bank-import", label: "Import a bank statement", permission: "accounting.add_bankstatementline",
        also: ["accounting.view_bankstatement"], hidden: true,
        keywords: "bank statement import csv file", load: () => import("../modules/accounts/StatementImport"),
      },
      {
        path: "restatements", label: "Restate foreign balances", permission: "accounting.post_restatement",
        also: ["accounting.view_restatement"],
        keywords: "restatement closing rate year end foreign exchange unrealised fx revalue", load: () => import("../modules/accounts/Restatements"),
      },
      {
        path: "tax-depreciation", label: "Tax depreciation by block", permission: "assets.view_taxdepreciationyear",
        also: ["assets.view_taxblockrate", "assets.view_taxblockopening", "assets.view_taxblock"],
        keywords: "income tax depreciation block wdv written down value 180 days schedule deferred tax", load: () => import("../modules/accounts/TaxDepreciation"),
      },
      {
        path: "trial-balance", label: "Trial balance", permission: "accounting.view_journalentry",
        keywords: "tb balances", load: () => import("../modules/accounts/TrialBalance"),
      },
      {
        path: "profit-and-loss", label: "Profit and loss", permission: "accounting.view_journalentry",
        keywords: "p&l income statement", load: () => import("../modules/accounts/ProfitLoss"),
      },
      {
        path: "balance-sheet", label: "Balance sheet", permission: "accounting.view_journalentry",
        keywords: "position assets liabilities", load: () => import("../modules/accounts/BalanceSheet"),
      },
      {
        path: "schedule-iii-balance-sheet", label: "Balance sheet (Schedule III)", permission: "accounting.view_journalentry",
        keywords: "annual accounts schedule iii division i balance sheet comparative previous year current non-current",
        load: () => import("../modules/accounts/ScheduleBalanceSheet"),
      },
      {
        path: "schedule-iii-profit-and-loss", label: "Profit and loss (Schedule III)", permission: "accounting.view_journalentry",
        keywords: "annual accounts schedule iii statement of profit and loss comparative previous year",
        load: () => import("../modules/accounts/ScheduleProfitLoss"),
      },
      {
        path: "cash-flow", label: "Cash-flow statement", permission: "accounting.view_journalentry",
        keywords: "annual accounts cash flow as 3 indirect method operating investing financing",
        load: () => import("../modules/accounts/CashFlow"),
      },
      {
        path: "day-book", label: "Day book", permission: "accounting.view_journalentry",
        keywords: "day book daybook journal register entries by date excel",
        load: () => import("../modules/accounts/DayBook"),
      },
      {
        path: "gst", label: "GST returns", permission: "gst.compile_returns",
        keywords: "gstr1 gstr3b tax return", load: () => import("../modules/accounts/GstReturns"),
      },
      {
        // w3-gst part 2: the annual return and its reconciliation, compiled from the year's returns and the books.
        path: "gstr9", label: "GSTR-9 annual return", permission: "gst.compile_returns",
        keywords: "gstr-9 gstr9 annual return year tables 4 to 19 json portal",
        load: () => import("../modules/gst/Gstr9"),
        help: {
          what: "GSTR-9 for a financial year: tables 4 and 5 from the year's GSTR-1, 6 to 9 from its GSTR-3B, Part V from the next year's returns to 30 November.",
          steps: [
            "Pick the year; rows from the next year's returns are flagged as such.",
            "Read the warnings and what these books do not keep before filing.",
            "GSTR-9 JSON downloads the portal's file, to check in the offline tool.",
          ],
        },
      },
      {
        path: "gstr9c", label: "GSTR-9C reconciliation", permission: "gst.compile_returns",
        keywords: "gstr-9c gstr9c reconciliation turnover books annual accounts audit",
        load: () => import("../modules/gst/Gstr9c"),
        help: {
          what: "The books' turnover set against the annual return's, each difference listed, with tax by rate and input credit.",
          steps: [
            "Pick the year; 5A is revenue from operations in the annual accounts.",
            "Each difference is listed in table 6 with what caused it; 5R is what is left unexplained.",
          ],
        },
      },
      {
        path: "annual-returns", label: "Annual returns filed", singular: "annual return filed",
        permission: "gst.view_annualreturnfiled", create: "gst.add_annualreturnfiled",
        keywords: "gstr-9 gstr-9c filed arn annual",
        load: () => import("../modules/gst/AnnualReturns"), detail: () => import("../modules/gst/AnnualReturnForm"),
        help: {
          what: "GSTR-9 and 9C as filed on the portal, each with its figures kept as compiled that day.",
          steps: [
            "Recorded once the year has ended and its twelve GSTR-1 and GSTR-3B are recorded filed; 9C after 9.",
            "Never edited: the portal does not revise an annual return.",
          ],
        },
      },
      {
        path: "statutory-calendar", label: "Statutory calendar", permission: "accounting.view_duedaterule",
        keywords: "due dates calendar gstr-1 gstr-3b tds tcs deposit quarterly statement pf esi professional tax advance tax unfiled unpaid",
        load: () => import("../modules/gst/StatutoryCalendar"),
        help: {
          what: "Every due date in a span of days, with what is still unfiled or unpaid for it, read from the records that say so.",
          steps: [
            "Pick the days; each row says the period, the state and what is left.",
            "Open goes to the screen where the filing or payment is recorded.",
          ],
        },
      },
      {
        path: "self-invoices", label: "Self-invoices", permission: "gst.view_selfinvoice", create: "gst.add_selfinvoice",
        keywords: "reverse charge rcm self invoice unregistered supplier 31(3)(f) rule 47a",
        load: () => import("../modules/gst/SelfInvoices"), detail: () => import("../modules/gst/SelfInvoiceForm"),
      },
      {
        path: "payment-vouchers", label: "Payment vouchers", permission: "gst.view_paymentvoucher",
        create: "gst.add_paymentvoucher", keywords: "reverse charge rcm payment voucher 31(3)(g) rule 52",
        load: () => import("../modules/gst/PaymentVouchers"), detail: () => import("../modules/gst/PaymentVoucherForm"),
      },
      {
        path: "gst-challans", label: "GST cash challans", permission: "gst.view_gstcashpayment",
        create: "gst.add_gstcashpayment", keywords: "reverse charge rcm cash challan pmt-06 cpin table 6.1",
        load: () => import("../modules/gst/GstChallans"), detail: () => import("../modules/gst/GstChallanForm"),
      },
      {
        path: "gst-cash-ledger", label: "GST cash ledger", permission: "gst.view_gstcashpayment",
        keywords: "electronic cash ledger reverse charge deposited set off",
        load: () => import("../modules/gst/GstCashLedger"),
      },
      {
        path: "gstr2b", label: "Input credit against GSTR-2B", permission: "gst.compile_returns",
        keywords: "gstr2b 2b itc input tax credit reconcile match supplier filed", load: () => import("../modules/accounts/Gstr2b"),
      },
      {
        path: "itc-ledger", label: "Input credit ledger", permission: "gst.compile_returns",
        keywords: "itc input tax credit claimed ledger rule 37 review 4a 4b 4d",
        load: () => import("../modules/gst/ItcLedger"),
      },
      {
        path: "credit-reversals", label: "Credit reversals", permission: "gst.view_creditreversal",
        keywords: "rule 37 180 days reversal reclaim 17(5) blocked 16(4) lapsed 4b 4d itc",
        load: () => import("../modules/gst/CreditReversals"),
      },
      {
        path: "blocked-credits", label: "Blocked credit (s.17(5))", permission: "gst.view_blockedcredit",
        create: "gst.add_blockedcredit", keywords: "17(5) blocked ineligible itc motor vehicle food 4b1",
        load: () => import("../modules/gst/BlockedCredits"), detail: () => import("../modules/gst/BlockedCreditForm"),
      },
      {
        path: "gst-set-off-working", label: "GST set-off working", permission: "gst.view_gstsetoff",
        keywords: "set off utilisation credit ledger rule 88a section 49 cash interest late fee",
        load: () => import("../modules/gst/GstSetOffWorking"),
      },
      {
        path: "gst-set-offs", label: "GST set-offs", permission: "gst.view_gstsetoff", create: "gst.add_gstsetoff",
        keywords: "set off challan pmt-06 cpin cash ledger interest section 50 late fee 47 table 6.1",
        load: () => import("../modules/gst/GstSetOffs"), detail: () => import("../modules/gst/GstSetOffForm"),
      },
      {
        path: "gst-ledger-accounts", label: "GST ledger accounts", permission: "gst.view_gstledgers",
        create: "gst.add_gstledgers", keywords: "gst input output tax account cash ledger blocked lapsed interest late fee opening credit",
        load: () => import("../modules/gst/GstLedgerAccounts"), detail: () => import("../modules/gst/GstLedgerAccountsForm"),
      },
      {
        path: "assets", label: "Fixed assets", permission: "assets.view_fixedasset",
        create: "assets.add_fixedasset",
        keywords: "machine building vehicle depreciation capital", load: () => import("../modules/accounts/Assets"),
        detail: () => import("../modules/accounts/AssetForm"),
      },
      {
        path: "asset-register", label: "Fixed asset register", permission: "assets.view_fixedasset",
        keywords: "book value depreciation register", load: () => import("../modules/accounts/AssetRegister"),
      },
      {
        path: "fixed-asset-schedule", label: "Fixed asset schedule", permission: "assets.view_fixedasset",
        keywords: "notes to accounts schedule iii ppe gross block net block accumulated depreciation companies act",
        load: () => import("../modules/assets/FixedAssetSchedule"),
        help: {
          what: "The fixed-asset note to the accounts: for each category the gross block, the depreciation and the net block, opening to closing, with the depreciation policy Schedule II asks the notes to state.",
          steps: [
            "Choose the period: the financial year, from 1 April.",
            "Each row foots: opening, plus additions, less disposals, plus adjustments, is the closing. Adjustments are a capitalisation undone, and what the old system had depreciated on an asset brought in at go-live.",
            "Excel gives the same figures as a workbook for the auditors.",
          ],
        },
      },
      {
        path: "useful-lives", label: "Useful lives (Schedule II)", singular: "Class of asset", permission: "assets.view_usefullifeclass",
        create: "assets.add_usefullifeclass",
        keywords: "schedule ii part c useful life nesd extra shift companies act", load: () => import("../modules/assets/UsefulLifeClasses"),
        detail: () => import("../modules/assets/UsefulLifeClassForm"),
        help: {
          what: "Schedule II Part C: each class of asset, the life the law gives it, and whether it earns extra shift depreciation.",
          steps: [
            "Loaded by manage.py load_schedule_ii, each life marked unconfirmed until the accountant has checked it against the official text.",
            "Give a category its class (Asset categories), then a life from the first of a month: Part C's unless a justification is given.",
            "A machine that worked double or triple shift gets the days on its own page (Shift working) before the month's depreciation run.",
          ],
        },
      },
      {
        path: "bank-statements", label: "Bank statements", permission: "accounting.view_bankstatement",
        create: "accounting.add_bankstatement",
        keywords: "reconciliation brs bank reconcile cheque unpresented", load: () => import("../modules/accounts/BankStatements"),
        detail: () => import("../modules/accounts/BankStatementForm"),
      },
      {
        // What was outstanding at a bank's cut-off, the day its reconciliation starts (O615): listed once, then
        // matched as the statements show it, or cancelled by the entry that put its money back.
        path: "bank-cut-off", label: "Outstanding at a bank's cut-off", singular: "item outstanding at a bank's cut-off", permission: "accounting.view_bankcutoffitem",
        create: "accounting.add_bankcutoffitem",
        keywords: "reconciliation brs cut-off reconciled from outstanding cheque opening unpresented go-live",
        load: () => import("../modules/accounts/BankCutOffItems"),
        detail: () => import("../modules/accounts/BankCutOffItemForm"),
      },
      {
        path: "tds-deducted", label: "TDS deducted", permission: "purchasing.view_tdsdeduction",
        keywords: "tds 194q 194c 194j deducted vendor withholding", load: () => import("../modules/accounts/TdsDeductions"),
        detail: () => import("../modules/accounts/TdsDeductionForm"),
      },
      {
        path: "tds-challans", label: "TDS challans", permission: "purchasing.view_tdschallan",
        create: "purchasing.add_tdschallan",
        keywords: "tds challan itns pay over bsr", load: () => import("../modules/accounts/TdsChallans"),
        detail: () => import("../modules/accounts/TdsChallanForm"),
      },
      {
        path: "tds-return", label: "TDS return", permission: "purchasing.view_tdsdeduction",
        keywords: "quarterly tds return statement form", load: () => import("../modules/accounts/TdsReturn"),
      },
      {
        // w3-gst part 2: interest and fees on TDS deducted, deposited or filed late, booked and paid by challan.
        path: "tds-charges-owed", label: "TDS interest and fees owed", permission: "purchasing.view_tdscharge",
        keywords: "tds interest 201(1A) late deposit late deduction 1.5% 234E late fee statement owed",
        load: () => import("../modules/accounts/TdsChargesOwed"),
        help: {
          what: "What the law charges on the TDS kept here, to a day: interest on tax deducted or paid over late, and the fee on a statement filed late.",
          steps: [
            "Pick the day to work it to; each row says what it is on, between which days, and what is left to book.",
            "Book opens the charge filled in; interest on a deposit is booked once the tax is paid.",
            "Where TRACES counts calendar months and would ask more, it is said beside the row.",
          ],
        },
      },
      {
        path: "tds-charges", label: "TDS interest and fees", singular: "TDS charge", permission: "purchasing.view_tdscharge",
        create: "purchasing.add_tdscharge",
        keywords: "tds interest fee 201(1A) 234E booked charge reverse",
        load: () => import("../modules/accounts/TdsCharges"), detail: () => import("../modules/accounts/TdsChargeForm"),
        help: {
          what: "Interest and fees on TDS as booked: Dr the expense account / Cr the section's TDS payable, then paid over by challan.",
          steps: [
            "New: the charge, the deduction (or the statement and its quarter), the expense account and the day.",
            "Booked is what is owed to the day less what is booked already; a later filing is a second row.",
            "Reverse takes one back while no live challan has paid it.",
          ],
        },
      },
      {
        path: "tds-charge-challans", label: "Pay TDS interest and fees", singular: "TDS charge challan", permission: "purchasing.view_tdschallan",
        create: "purchasing.add_tdschallan", hidden: true,
        keywords: "tds interest fee challan pay over 281",
        load: () => import("../modules/accounts/TdsChallans"), detail: () => import("../modules/accounts/TdsChargeChallanForm"),
      },
      {
        path: "tds-statements", label: "TDS statements filed", permission: "accounting.view_tdsstatement",
        create: "accounting.add_tdsstatement",
        keywords: "tds tcs quarterly statement return filed token receipt quarter 234E",
        load: () => import("../modules/accounts/TdsStatements"), detail: () => import("../modules/accounts/TdsStatementForm"),
        help: {
          what: "Each quarter's TDS or TCS statement as filed, with the portal's receipt. The day filed decides the s.234E fee.",
          steps: ["New: the form, the quarter's first day, the day filed and the receipt.", "A statement is corrected on the portal, never edited here."],
        },
      },
      {
        path: "tcs-collected", label: "TCS collected", permission: "sales.view_tcscollection",
        keywords: "tcs 206c 394 scrap collected due", load: () => import("../modules/accounts/TcsCollected"),
      },
      {
        path: "tcs-challans", label: "TCS challans", permission: "sales.view_tcschallan",
        create: "sales.add_tcschallan",
        keywords: "tcs challan pay over bsr scrap", load: () => import("../modules/accounts/TcsChallans"),
        detail: () => import("../modules/accounts/TcsChallanForm"),
      },
      {
        path: "tcs-return", label: "TCS return", permission: "sales.view_tcscollection",
        keywords: "quarterly tcs return statement form", load: () => import("../modules/accounts/TcsReturn"),
      },
      {
        path: "tcs-declarations", label: "TCS declarations", permission: "accounting.view_tcsdeclaration",
        create: "accounting.add_tcsdeclaration",
        keywords: "form declaration tcs exempt manufacture buyer", load: () => import("../modules/accounts/TcsDeclarations"),
        detail: () => import("../modules/accounts/TcsDeclarationForm"),
      },
      {
        path: "tcs-certificates", label: "TCS certificates", permission: "accounting.view_tcscertificate",
        create: "accounting.add_tcscertificate",
        keywords: "tcs lower rate collection certificate 206c(9) scrap buyer", load: () => import("../modules/accounts/TcsCertificates"),
        detail: () => import("../modules/accounts/TcsCertificateForm"),
      },
      {
        path: "bank-stock-statement", label: "Bank stock statement", permission: "accounting.view_journalentry",
        keywords: "bank stock statement drawing power cash credit debtors creditors margin",
        load: () => import("../modules/accounts/BankStockStatement"),
      },
      {
        path: "msme-payments", label: "MSME payments", permission: "purchasing.view_bill",
        also: ["purchasing.view_purchaseorder"],
        keywords: "msme 43b udyam 45 days micro small late payment interest section 16 22 23", load: () => import("../modules/accounts/MsmeReport"),
      },
      {
        path: "customer-tds", label: "TDS by customers", singular: "TDS a customer deducted", permission: "sales.view_customertds",
        create: "sales.add_customertds",
        keywords: "tds receivable 26as form 16a customer deducted", load: () => import("../modules/accounts/CustomerTdsList"),
        detail: () => import("../modules/accounts/CustomerTdsForm"),
      },
      {
        // w3-gst part 3: Form 26AS kept and matched to the TDS customers deducted, by TAN, section and amount.
        path: "form-26as", label: "Form 26AS", permission: "gst.view_form26as",
        keywords: "26as traces tds credit customer deducted match tan reconcile annual tax statement",
        load: () => import("../modules/gst/Form26as"),
        help: {
          what: "The year's Form 26AS from TRACES against the TDS customers deducted: matched by the deductor's TAN, the section and the tax, and what is on one side only.",
          steps: [
            "Download Form 26AS from TRACES as text and keep it here; a later one of the year carries the matches.",
            "A TAN no customer has yet: match its line by hand, and the TAN register learns it.",
            "A match wrong: Undo, saying why. The deduction is unconfirmed again and the line free.",
          ],
        },
      },
      {
        path: "deductor-tans", label: "Deductor TANs", singular: "Deductor TAN", permission: "gst.view_deductortan",
        create: "gst.add_deductortan",
        keywords: "tan deductor customer 26as register", load: () => import("../modules/gst/DeductorTans"),
        detail: () => import("../modules/gst/DeductorTanForm"),
      },
      {
        path: "bad-debts", label: "Bad debts", permission: "sales.view_invoicewriteoff",
        keywords: "write off bad debt recover uncollectable", load: () => import("../modules/accounts/WriteOffs"),
        detail: () => import("../modules/accounts/WriteOffForm"),
      },
      {
        path: "asset-categories", label: "Asset categories", permission: "assets.view_assetcategory",
        create: "assets.add_assetcategory",
        keywords: "depreciation method life", load: () => import("../modules/accounts/AssetCategories"),
        detail: () => import("../modules/accounts/AssetCategoryForm"),
      },
      {
        path: "e-invoices", label: "E-invoices", permission: "gst.view_einvoice",
        create: "gst.add_einvoice",
        keywords: "irn einvoice gst portal", load: () => import("../modules/gst/EInvoices"),
        detail: () => import("../modules/gst/EInvoiceForm"),
      },
      {
        path: "eway-bills", label: "E-way bills", permission: "gst.view_ewaybill",
        create: "gst.add_ewaybill",
        keywords: "eway e-way transport vehicle lr", load: () => import("../modules/gst/EwayBills"),
        detail: () => import("../modules/gst/EwayBillForm"),
      },
      {
        path: "where-goods-went", label: "Where goods went", permission: "gst.view_ewaybill",
        keywords: "delivery state port export eway posted invoice", load: () => import("../modules/gst/WhereItWent"),
      },
      {
        // The GST officer's master data: a rep picks a port on an order (core.view_address) but has no Accounts tab.
        path: "ports", label: "Ports and depots", singular: "port or depot", permission: "gst.view_ewaybill", create: "core.add_address",
        keywords: "port icd cfs export jnpt nhava sheva", load: () => import("../modules/gst/Ports"),
        detail: () => import("../modules/gst/PortForm"),
      },
    ],
  },
  {
    key: "payroll",
    label: "People",
    icon: "people",
    screens: [
      {
        path: "leave", label: "Leave", singular: "leave request", permission: "hr.view_leaverequest", create: "hr.add_leaverequest",
        keywords: "holiday absence time off vacation sick", load: () => import("../modules/payroll/LeaveList"),
        detail: () => import("../modules/payroll/LeaveForm"),
      },
      {
        path: "claims", label: "Expense claims", permission: "hr.view_expenseclaim", create: "hr.add_expenseclaim",
        also: ["hr.view_expenseline"],
        keywords: "expense claim reimbursement travel conveyance spent", load: () => import("../modules/payroll/Claims"),
        detail: () => import("../modules/payroll/ClaimForm"),
      },
      {
        path: "timesheets", label: "Timesheets", permission: "hr.view_timesheet", create: "hr.add_timesheet",
        also: ["hr.view_timesheetentry"],
        keywords: "timesheet hours worked time billable overtime", load: () => import("../modules/payroll/Timesheets"),
        detail: () => import("../modules/payroll/TimesheetForm"),
      },
      {
        path: "appraisals", label: "Appraisals", permission: "hr.view_appraisal", create: "hr.add_appraisal",
        keywords: "appraisal review rating performance", load: () => import("../modules/payroll/Appraisals"),
        detail: () => import("../modules/payroll/AppraisalForm"),
      },
      {
        path: "openings", label: "Job openings", permission: "hr.view_jobopening", create: "hr.add_jobopening",
        also: ["hr.view_applicant"],
        keywords: "recruitment vacancy opening hiring", load: () => import("../modules/payroll/Openings"),
        detail: () => import("../modules/payroll/OpeningForm"),
      },
      {
        path: "applicants", label: "Applicants", permission: "hr.view_applicant", create: "hr.add_applicant",
        keywords: "applicant candidate interview offer hire", load: () => import("../modules/payroll/Applicants"),
        detail: () => import("../modules/payroll/ApplicantForm"),
      },
      {
        path: "runs", label: "Pay runs", permission: "hr.view_payrun", create: "hr.add_payrun",
        keywords: "salary wages payslip", load: () => import("../modules/payroll/PayRuns"),
        detail: () => import("../modules/payroll/PayRunForm"),
      },
      {
        // One slip's lines, opened from its run (hr2); the list is not offered on its own.
        path: "payslips", label: "Payslips", permission: "hr.view_payslip", hidden: true,
        keywords: "payslip salary slip arrears lines", load: () => import("../modules/payroll/Payslips"),
        detail: () => import("../modules/payroll/PayslipForm"),
      },
      {
        path: "my-payslips", label: "My payslips", permission: "hr.view_own_payslip",
        keywords: "my payslip salary slip wages", load: () => import("../modules/payroll/MyPayslips"),
      },
      {
        path: "my-tax-year", label: "My tax year", permission: "hr.view_own_payslip",
        keywords: "my income tax tds salary certificate part b", load: () => import("../modules/payroll/MyTaxYear"),
      },
      {
        path: "pay-details", label: "Bank and PAN", singular: "bank and PAN details", permission: "hr.view_employeepaydetails",
        create: "hr.add_employeepaydetails",
        keywords: "bank account ifsc pan date of birth", load: () => import("../modules/payroll/PayDetails"),
        detail: () => import("../modules/payroll/PayDetailsForm"),
      },
      {
        path: "advances", label: "Advances and loans", singular: "advance or loan", permission: "hr.view_salaryadvance",
        create: "hr.add_salaryadvance",
        keywords: "salary advance loan recovery instalment", load: () => import("../modules/payroll/Advances"),
        detail: () => import("../modules/payroll/AdvanceForm"),
      },
      {
        path: "final-settlements", label: "Full and final settlements", permission: "hr.view_fullandfinalsettlement",
        create: "hr.add_fullandfinalsettlement",
        keywords: "full and final settlement f&f leaver leave encashment notice pay gratuity",
        load: () => import("../modules/payroll/Settlements"), detail: () => import("../modules/payroll/SettlementForm"),
      },
      {
        path: "settlement-worksheet", label: "Settlement worksheet", permission: "hr.view_fullandfinalsettlement",
        keywords: "full and final settlement preview leaver dues", load: () => import("../modules/payroll/SettlementWorksheet"),
      },
      {
        path: "comp-offs", label: "Comp-off", permission: "hr.view_compoffgrant", create: "hr.add_compoffgrant",
        keywords: "comp off compensatory holiday worked overtime time off", load: () => import("../modules/payroll/CompOffs"),
        detail: () => import("../modules/payroll/CompOffForm"),
      },
      {
        path: "labour-registers", label: "Muster roll, wages and overtime", permission: "hr.view_attendanceday",
        keywords: "muster roll register of wages overtime register form code on wages osh",
        load: () => import("../modules/payroll/LabourRegisters"),
      },
      {
        path: "owed-back", label: "Owed back by former employees", singular: "repayment or write-off", permission: "hr.view_shortfallsettlement",
        create: "hr.add_shortfallsettlement",
        keywords: "leaver shortfall receivable paid back write off", load: () => import("../modules/payroll/ShortfallSettlements"),
        detail: () => import("../modules/payroll/ShortfallSettlementForm"),
      },
      {
        path: "registers", label: "Statutory registers", permission: "hr.view_payslip",
        keywords: "professional tax pt labour welfare fund lwf register", load: () => import("../modules/payroll/StatutoryRegisters"),
      },
      {
        path: "salary-files", label: "Bank files", permission: "hr.view_salarytransferfile",
        keywords: "bank file salary transfer neft bulk upload", load: () => import("../modules/payroll/SalaryFiles"),
        detail: () => import("../modules/payroll/SalaryFileForm"), also: ["hr.view_salarytransfer"],
      },
      {
        path: "statutory-figures", label: "Statutory figures", permission: "hr.view_statutoryfigure",
        create: "hr.add_statutoryfigure",
        keywords: "epf eps wage ceiling overtime multiple law", load: () => import("../modules/payroll/StatutoryFigures"),
        detail: () => import("../modules/payroll/StatutoryFigureForm"),
      },
      {
        path: "minimum-wages", label: "Minimum wages", permission: "hr.view_minimumwage",
        create: "hr.add_minimumwage",
        keywords: "minimum wage vda scheduled employment skill zone bonus ceiling", load: () => import("../modules/payroll/MinimumWages"),
        detail: () => import("../modules/payroll/MinimumWageForm"),
      },
      {
        path: "salary-tax", label: "Salary tax", permission: "hr.view_salarytaxschedule",
        create: "hr.add_salarytaxschedule",
        keywords: "income tax tds salary slab regime rebate standard deduction 392 192 cess", load: () => import("../modules/payroll/SalaryTaxSchedules"),
        detail: () => import("../modules/payroll/SalaryTaxScheduleForm"),
      },
      {
        path: "tax-years", label: "Tax years", permission: "hr.view_employeetaxyear",
        create: "hr.add_employeetaxyear",
        keywords: "income tax regime previous employer form 12b year to date tds", load: () => import("../modules/payroll/EmployeeTaxYears"),
        detail: () => import("../modules/payroll/EmployeeTaxYearForm"),
      },
      {
        path: "salary-tax-return", label: "Salary tax statement", permission: "hr.view_payslip",
        keywords: "quarterly tds salary statement return annexure challan", load: () => import("../modules/payroll/SalaryTaxReturn"),
      },
      {
        path: "salary-tax-statements", label: "Tax year statements", permission: "hr.view_payslip",
        keywords: "tds salary certificate part b annual tax year", load: () => import("../modules/payroll/SalaryTaxStatements"),
      },
      {
        path: "dues", label: "Statutory dues", permission: "hr.view_statutoryremittance",
        keywords: "pf esi tds professional tax remittance", load: () => import("../modules/payroll/Liabilities"),
      },
      {
        path: "employees", label: "Employees", permission: "hr.view_employee",
        create: "hr.add_employee",
        keywords: "staff worker operator person hire", load: () => import("../modules/payroll/Employees"),
        detail: () => import("../modules/payroll/EmployeeForm"),
      },
      {
        path: "attendance", label: "Attendance", singular: "day's attendance", permission: "hr.view_attendanceday", create: "hr.add_attendanceday",
        keywords: "attendance register shift present absent half day late overtime",
        load: () => import("../modules/payroll/Attendance"),
        detail: () => import("../modules/payroll/AttendanceForm"),
      },
      {
        path: "punch-file", label: "Punch file", permission: "hr.add_attendanceday",
        keywords: "biometric reader punch csv import attendance", load: () => import("../modules/payroll/PunchFile"),
      },
      {
        path: "attendance-gaps", label: "Not yet marked", permission: "hr.view_attendanceday",
        keywords: "attendance unmarked day rated pay run gaps", load: () => import("../modules/payroll/AttendanceGaps"),
      },
      {
        path: "half-punches", label: "Half punches", permission: "hr.view_halfpunch",
        keywords: "punch in only out only biometric reader missed punch",
        load: () => import("../modules/payroll/HalfPunches"), detail: () => import("../modules/payroll/HalfPunchForm"),
      },
      {
        path: "employee-documents", label: "Employee papers", permission: "hr.view_employeedocument",
        create: "hr.add_employeedocument", keywords: "documents id aadhaar pan passport driving licence medical fitness certificate expiry",
        load: () => import("../modules/payroll/EmployeeDocuments"), detail: () => import("../modules/payroll/EmployeeDocumentForm"),
      },
      {
        path: "papers-due", label: "Papers and training lapsing", permission: "hr.view_employeedocument",
        keywords: "expiry expiring lapsed documents training renew", load: () => import("../modules/payroll/PapersDue"),
      },
      {
        path: "training", label: "Training", singular: "training record", permission: "hr.view_trainingrecord", create: "hr.add_trainingrecord",
        keywords: "training course induction safety first aid forklift",
        load: () => import("../modules/payroll/TrainingRecords"), detail: () => import("../modules/payroll/TrainingForm"),
      },
      {
        path: "accidents", label: "Accidents", permission: "hr.view_accident", create: "hr.add_accident",
        keywords: "accident injury dangerous occurrence form 18 factories act inspector",
        load: () => import("../modules/payroll/Accidents"), detail: () => import("../modules/payroll/AccidentForm"),
      },
      {
        path: "accident-register", label: "Register of accidents", permission: "hr.view_accident",
        keywords: "accident register dangerous occurrences form 26 days lost", load: () => import("../modules/payroll/AccidentRegister"),
      },
      {
        path: "departments", label: "Departments", permission: "hr.view_department",
        create: "hr.add_department",
        keywords: "department cost centre", load: () => import("../modules/payroll/Departments"),
        detail: () => import("../modules/payroll/DepartmentForm"),
      },
      {
        path: "pay-components", label: "Pay components", permission: "hr.view_paycomponent",
        create: "hr.add_paycomponent",
        keywords: "earning deduction pf esi professional tax slab", load: () => import("../modules/payroll/PayComponents"),
        detail: () => import("../modules/payroll/PayComponentForm"),
      },
      {
        // Made and changed here (O719).
        path: "leave-policies", label: "Leave policies", permission: "hr.view_leavepolicy",
        create: "hr.add_leavepolicy",
        keywords: "leave entitlement days maternity half pay esi", load: () => import("../modules/payroll/LeavePolicies"),
        detail: () => import("../modules/payroll/LeavePolicyForm"),
      },
      {
        path: "leave-entitlements", label: "Leave allowances", permission: "hr.view_leaveentitlement",
        create: "hr.add_leaveentitlement",
        keywords: "leave entitlement allowance carried over", load: () => import("../modules/payroll/LeaveEntitlements"),
        detail: () => import("../modules/payroll/LeaveEntitlementForm"),
      },
      {
        path: "leave-year-closes", label: "Leave year ends", permission: "hr.view_leaveyearclose",
        create: "hr.add_leaveyearclose",
        keywords: "leave year end carry forward lapse close reopen", load: () => import("../modules/payroll/LeaveYearCloses"),
        detail: () => import("../modules/payroll/LeaveYearCloseForm"),
      },
      {
        path: "pay-revisions", label: "Pay revisions", permission: "hr.view_payrevision",
        create: "hr.add_payrevision",
        keywords: "pay revision increment back dated arrears section 89 relief", load: () => import("../modules/payroll/PayRevisions"),
        detail: () => import("../modules/payroll/PayRevisionForm"),
      },
      {
        path: "bonus", label: "Bonus", permission: "hr.view_employeecompensation",
        keywords: "statutory bonus statement declare accounting year 8.33", load: () => import("../modules/payroll/Bonus"),
      },
      {
        path: "gratuity", label: "Gratuity", permission: "hr.view_employeecompensation",
        keywords: "gratuity provision years of service", load: () => import("../modules/payroll/Gratuity"),
      },
      {
        path: "labour-contractors", label: "Labour contractors", permission: "hr.view_labourcontractor",
        create: "hr.add_labourcontractor",
        keywords: "clra contract labour licence form xii xiii", load: () => import("../modules/payroll/LabourContractors"),
        detail: () => import("../modules/payroll/LabourContractorForm"),
      },
      {
        path: "remittances", label: "Statutory remittances", permission: "hr.view_statutoryremittance",
        create: "hr.add_statutoryremittance",
        keywords: "pf esi tds paid challan", load: () => import("../modules/payroll/Remittances"),
        detail: () => import("../modules/payroll/RemittanceForm"),
      },
    ],
  },
  {
    key: "stores",
    label: "Stores",
    icon: "stock",
    screens: [
      {
        path: "on-hand", label: "Stock on hand", permission: "inventory.view_stockmovement",
        keywords: "inventory stock valuation balance", load: () => import("../modules/stores/StockOnHand"),
      },
      {
        path: "movements", label: "Movements", permission: "inventory.view_stockmovement",
        keywords: "stock ledger in out", load: () => import("../modules/stores/Movements"),
      },
      {
        path: "picking", label: "Pick list", permission: "sales.view_delivery",
        keywords: "pick list route bins batches today's deliveries dispatch", load: () => import("../modules/stores/Picking"),
      },
      {
        path: "items", label: "Items", permission: "inventory.view_item", create: "inventory.add_item",
        keywords: "product sku material", load: () => import("../modules/stores/Items"),
        detail: () => import("../modules/stores/ItemForm"),
      },
      {
        path: "warehouses", label: "Warehouses", permission: "inventory.view_warehouse",
        keep: "inventory.change_warehouse",
        create: "inventory.add_warehouse",
        keywords: "store godown location quarantine", load: () => import("../modules/stores/Warehouses"),
        detail: () => import("../modules/stores/WarehouseForm"),
      },
      {
        path: "item-templates", label: "Item templates", permission: "inventory.view_itemtemplate",
        create: "inventory.add_itemtemplate",
        keywords: "variant size colour template", load: () => import("../modules/stores/ItemTemplates"),
        detail: () => import("../modules/stores/ItemTemplateForm"),
      },
      {
        path: "item-attributes", label: "Item attributes", permission: "inventory.view_itemattribute",
        create: "inventory.add_itemattribute",
        keywords: "variant attribute size colour", load: () => import("../modules/stores/ItemAttributes"),
        detail: () => import("../modules/stores/ItemAttributeForm"),
      },
      {
        path: "scan", label: "Scan", permission: "inventory.view_stockmovement",
        keywords: "scan barcode handheld receive pick issue count transfer gtin bin label",
        load: () => import("../modules/stores/Scan"),
      },
      {
        path: "scan-receive", label: "Receive by scan", permission: "purchasing.view_goodsreceipt", hidden: true,
        load: () => import("../modules/stores/Scan"),
        detail: () => import("../modules/stores/ScanInto").then((module) => ({ default: module.ScanReceive })),
      },
      {
        path: "scan-pick", label: "Pick by scan", permission: "sales.view_delivery", hidden: true,
        load: () => import("../modules/stores/Scan"),
        detail: () => import("../modules/stores/ScanInto").then((module) => ({ default: module.ScanPick })),
      },
      {
        path: "scan-issue", label: "Issue by scan", permission: "manufacturing.view_materialissue", hidden: true,
        load: () => import("../modules/stores/Scan"),
        detail: () => import("../modules/stores/ScanInto").then((module) => ({ default: module.ScanIssue })),
      },
      {
        path: "scan-transfer", label: "Transfer by scan", permission: "inventory.view_stocktransfer", hidden: true,
        load: () => import("../modules/stores/Scan"),
        detail: () => import("../modules/stores/ScanInto").then((module) => ({ default: module.ScanTransfer })),
      },
      {
        path: "scan-count", label: "Count by scan", permission: "inventory.view_stockcount", hidden: true,
        load: () => import("../modules/stores/Scan"),
        detail: () => import("../modules/stores/ScanInto").then((module) => ({ default: module.ScanCount })),
      },
      {
        path: "counts", label: "Stock counts", permission: "inventory.view_stockcount", create: "inventory.add_stockcount",
        keywords: "physical count stocktake verification", load: () => import("../modules/stores/Counts"),
        detail: () => import("../modules/stores/CountForm"),
      },
      {
        path: "indents", label: "Indents", permission: "inventory.view_indent", create: "inventory.add_indent",
        keywords: "indent request slip department requisition stores", load: () => import("../modules/stores/Indents"),
        detail: () => import("../modules/stores/IndentForm"),
      },
      {
        path: "issues", label: "Store issues", permission: "inventory.view_storeissue", create: "inventory.add_storeissue",
        keywords: "issue slip consumption department cost centre machine oil spares stationery",
        load: () => import("../modules/stores/StoreIssues"),
        detail: () => import("../modules/stores/StoreIssueForm"),
      },
      {
        path: "issue-returns", label: "Returns to stores", permission: "inventory.view_storereturn",
        keywords: "return unused issued back to stores", load: () => import("../modules/stores/StoreReturns"),
        detail: () => import("../modules/stores/StoreReturnForm"),
      },
      {
        path: "gate", label: "Gate register", singular: "vehicle visit", permission: "inventory.view_gatevisit", create: "inventory.add_gatevisit",
        keywords: "vehicle truck lorry in out security gate weighbridge", load: () => import("../modules/stores/GateVisits"),
        detail: () => import("../modules/stores/GateVisitForm"),
      },
      {
        path: "weighings", label: "Weighbridge slips", permission: "inventory.view_weighing", hidden: true,
        keywords: "weighbridge gross tare net weight", load: () => import("../modules/stores/GateVisits"),
        detail: () => import("../modules/stores/WeighingForm"),
      },
      {
        path: "gate-passes", label: "Gate passes", permission: "inventory.view_gatepass", create: "inventory.add_gatepass",
        keywords: "returnable non returnable repair pass rgp nrgp", load: () => import("../modules/stores/GatePasses"),
        detail: () => import("../modules/stores/GatePassForm"),
      },
      {
        path: "transfers", label: "Transfers", permission: "inventory.view_stocktransfer", create: "inventory.add_stocktransfer",
        keywords: "move warehouse transit lorry branch", load: () => import("../modules/stores/Transfers"),
        detail: () => import("../modules/stores/TransferForm"),
      },
      {
        path: "adjustments", label: "Adjustments", permission: "inventory.view_stockadjustment", create: "inventory.add_stockadjustment",
        keywords: "write off damage scrap samples opening", load: () => import("../modules/stores/Adjustments"),
        detail: () => import("../modules/stores/AdjustmentForm"),
      },
      {
        path: "batches", label: "Batches", permission: "inventory.view_lot",
        keywords: "lot batch granule roll expiry", load: () => import("../modules/stores/Lots"),
        detail: () => import("../modules/stores/LotForm"),
      },
      {
        path: "reserved", label: "Reserved stock", permission: "inventory.view_stockreservation",
        keywords: "reservation allocated held promised", load: () => import("../modules/stores/Reservations"),
      },
      {
        path: "value", label: "Stock value", permission: "inventory.view_stock_value",
        // The server reads these from the stock ledger too (StockReportViewSet.required_permission): a holder of
        // the right alone (the Controller, the Bookkeeper: O348) is not offered a screen it cannot read.
        also: ["inventory.view_stockmovement"],
        keywords: "valuation inventory value report", load: () => import("../modules/stores/Valuation"),
      },
      {
        path: "against-books", label: "Stock against the books", permission: "inventory.view_stock_value",
        // The server reads these from the stock ledger too (StockReportViewSet.required_permission): a holder of
        // the right alone (the Controller, the Bookkeeper: O348) is not offered a screen it cannot read.
        also: ["inventory.view_stockmovement"],
        keywords: "reconciliation ledger inventory account", load: () => import("../modules/stores/Reconciliation"),
      },
      {
        path: "slow-moving", label: "Slow-moving stock", permission: "inventory.view_stock_value",
        // The server reads these from the stock ledger too (StockReportViewSet.required_permission): a holder of
        // the right alone (the Controller, the Bookkeeper: O348) is not offered a screen it cannot read.
        also: ["inventory.view_stockmovement"],
        keywords: "dead stock non moving aging", load: () => import("../modules/stores/SlowMoving"),
      },
      {
        path: "ageing", label: "Stock ageing", permission: "inventory.view_stockmovement",
        keywords: "aging age old stock days buckets", load: () => import("../modules/stores/StockAgeing"),
      },
      {
        path: "movement-summary", label: "Movement summary", permission: "inventory.view_stock_value",
        // The server reads these from the stock ledger too (StockReportViewSet.required_permission).
        also: ["inventory.view_stockmovement"],
        keywords: "movements in out by kind window", load: () => import("../modules/stores/MovementSummary"),
      },
      {
        path: "batches-expiring", label: "Batches expiring", permission: "inventory.view_lot",
        keywords: "lot batch expiry expiring shelf life", load: () => import("../modules/stores/LotsExpiring"),
      },
      {
        path: "consignment", label: "Consignment on hand", permission: "purchasing.view_purchaseorder",
        keywords: "consignment vendor stock on our shelf", load: () => import("../modules/stores/ConsignmentOnHand"),
      },
      {
        path: "negative", label: "Negative stock", permission: "inventory.view_stockmovement",
        keywords: "below zero errors", load: () => import("../modules/stores/Negative"),
      },
      {
        path: "bins", label: "Bins", permission: "inventory.view_storagebin", create: "inventory.add_storagebin",
        keywords: "location rack shelf", load: () => import("../modules/stores/Bins"),
        detail: () => import("../modules/stores/BinForm"),
      },
      {
        path: "reasons", label: "Adjustment reasons", permission: "inventory.view_adjustmentreason",
        create: "inventory.add_adjustmentreason",
        keywords: "write off reason account", load: () => import("../modules/stores/Reasons"),
        detail: () => import("../modules/stores/ReasonForm"),
      },
      {
        path: "packaging-types", label: "Returnable packaging", singular: "returnable packaging type", permission: "inventory.view_packagingtype",
        create: "inventory.add_packagingtype",
        keywords: "pallet jumbo bag core crate deposit returnable", load: () => import("../modules/stores/PackagingTypes"),
        detail: () => import("../modules/stores/PackagingTypeForm"),
      },
      {
        path: "packaging-movements", label: "Packaging movements", permission: "inventory.view_packagingmovement",
        create: "inventory.add_packagingmovement",
        keywords: "pallet jumbo bag core out back returnable", load: () => import("../modules/stores/PackagingMovements"),
        detail: () => import("../modules/stores/PackagingMovementForm"),
      },
      {
        path: "packaging-balances", label: "Packaging with parties", permission: "inventory.view_packagingmovement",
        keywords: "pallet jumbo bag core balance owed deposit", load: () => import("../modules/stores/PackagingBalances"),
      },
      {
        path: "classification", label: "ABC/XYZ classification", permission: "inventory.view_classificationrun",
        create: "inventory.add_classificationrun",
        keywords: "abc xyz pareto consumption value variability cycle count frequency",
        load: () => import("../modules/stores/Classifications"),
        detail: () => import("../modules/stores/ClassificationForm"),
      },
      {
        path: "cycle-count-due", label: "Due for counting", permission: "inventory.view_classificationrun",
        keywords: "cycle count due abc frequency overdue", load: () => import("../modules/stores/CycleCountDue"),
      },
      {
        path: "job-work", label: "Job-work challans", permission: "manufacturing.view_jobworkchallan",
        create: "manufacturing.add_jobworkchallan",
        keywords: "job worker challan itc-04 outside", load: () => import("../modules/stores/JobWork"),
        detail: () => import("../modules/stores/JobWorkForm"),
      },
      {
        path: "customer-material", label: "Customer material in", singular: "receipt of customer material", permission: "manufacturing.view_customermaterialreceipt",
        create: "manufacturing.add_customermaterialreceipt",
        keywords: "job work inward customer supplied", load: () => import("../modules/stores/CustomerReceipts"),
        detail: () => import("../modules/stores/CustomerReceiptForm"),
      },
      {
        path: "customer-material-back", label: "Customer material back", singular: "return of customer material", permission: "manufacturing.view_customermaterialreturn",
        create: "manufacturing.add_customermaterialreturn",
        keywords: "return customer supplied material", load: () => import("../modules/stores/CustomerReturns"),
        detail: () => import("../modules/stores/CustomerReturnForm"),
      },
    ],
  },
  {
    key: "settings",
    label: "Settings",
    icon: "settings",
    screens: [
      {
        path: "logins", label: "Logins and roles", singular: "login", permission: "auth.view_user", create: "auth.add_user",
        also: ["auth.view_group"],
        keywords: "users logins roles password access sign in deactivate leaver", load: () => import("../modules/settings/Logins"),
        detail: () => import("../modules/settings/LoginForm"),
        help: {
          what: "Who may sign in, and in which roles: each person's login, their roles and whether it still works.",
          steps: [
            "New makes a login: a name, the person's name and a first password they change at their first sign-in.",
            "Give roles on the login's page; a role that pays money or keeps logins is confirmed by a second person under Roles to confirm.",
            "Switch a leaver's login off rather than deleting it: what they did keeps naming them.",
          ],
        },
      },
      {
        path: "sign-ins", label: "Sign-ins", singular: "sign-in", permission: "core.view_signinevent",
        keywords: "sign in login failed password address device history security log out",
        load: () => import("../views/SignIns"),
        help: {
          what: "Every sign-in, failed sign-in and sign-out, with the time, the address and the device, for whoever keeps the logins.",
          steps: [
            "Narrow to Failed to see wrong passwords and codes; several from one address in a short time is someone guessing.",
            "Search by login to read one person's sign-ins.",
            "Nothing here can be changed or removed.",
          ],
        },
      },
      {
        path: "role-proposals", label: "Roles to confirm", permission: "core.view_roleproposal",
        keywords: "roles proposed confirm grant access second person", load: () => import("../modules/settings/RoleProposals"),
        detail: () => import("../modules/settings/RoleProposalForm"),
        help: {
          what: "Roles given to a login that wait for a second person to confirm them, because they pay money or keep logins.",
          steps: [
            "Open a proposal to read who proposed which role for whom.",
            "Confirm it if it is right; nobody confirms a role they proposed.",
            "Refuse it, saying why, if it is not.",
          ],
        },
      },
      {
        path: "import", label: "Bring old records in", permission: "core.import_records",
        keywords: "import csv go-live cutover opening balances old system migrate upload", load: () => import("../modules/settings/ImportRecords"),
        help: {
          what: "Bringing the old system's records in at go-live: parties, items, opening balances and open documents, from CSV files.",
          steps: [
            "Download the template for the kind of record and fill it in.",
            "Upload it: every row is checked and refused rows are listed with why, before anything is kept.",
            "Bring the rows in once nothing is refused.",
          ],
        },
      },
      {
        path: "custom-fields", label: "Custom fields", permission: "core.view_customfield",
        keep: "core.change_customfield",
        create: "core.add_customfield",
        keywords: "custom field column extra attribute add a field user defined", load: () => import("../modules/settings/CustomFields"),
        detail: () => import("../modules/settings/CustomFieldForm"),
        help: {
          what: "Extra fields the plant keeps on a kind of record (a customer's distributor code), shown on its form and list.",
          steps: [
            "New: choose the kind of record, name the field and say what it holds (text, a number, a day, yes or no, a choice).",
            "The field appears on that kind of record's form at once.",
            "Switch a field off rather than removing it once records hold values in it.",
          ],
        },
      },
      {
        path: "health", label: "Health", permission: "core.check_health",
        keywords: "health checks books agree trial balance backup disk server integrity sweep", load: () => import("../modules/settings/Health"),
        help: {
          what: "Whether the books agree with themselves and the server is well: trial balance, stock against the ledger, backups, disk.",
          steps: [
            "Read each check: green agrees, red names what disagrees.",
            "Open a red check's records to see where the difference is.",
            "Run the checks again after a correction.",
          ],
        },
      },
      {
        path: "edit-log", label: "Edit log", permission: "core.view_recordevent",
        keywords: "edit log audit trail changes old new values who changed history companies accounts rules",
        load: () => import("../modules/settings/EditLog"),
        help: {
          what: "Every change to every record: who changed what, from which value to which, and when (Companies (Accounts) Rules 2014, rule 3(1)).",
          steps: [
            "Narrow by the kind of record, by person or by day.",
            "Open a line to read each field's old and new value.",
            "The log is kept as written: nothing in it can be changed or removed.",
          ],
        },
      },
      {
        path: "problems", label: "Problems people hit", permission: "core.view_servererror",
        keywords: "errors problems server error reference traceback failed went wrong", load: () => import("../modules/settings/Problems"),
        detail: () => import("../modules/settings/ProblemForm"),
        help: {
          what: "What went wrong on the server when someone was working: each with its reference, the screen and the person.",
          steps: [
            "A person told “something went wrong” is given a reference; search for it here.",
            "Open it to read what the server was doing.",
            "Mark it dealt with once the cause is fixed.",
          ],
        },
      },
      {
        path: "company", label: "Company", permission: "core.view_company", create: "core.add_company",
        keep: "core.change_company",
        keywords: "base currency default accounts fiscal year gstin", load: () => import("../modules/settings/CompanyList"),
        detail: () => import("../modules/settings/CompanyForm"),
        help: {
          what: "Who the company is, the currency its books are kept in, and the accounts documents post to by default.",
          steps: [
            "Open the company to change its name, address, contacts or bank details: they print on every document.",
            "The logo every document prints is kept under Logo and letterhead.",
            "Default accounts are where a document posts when it names none of its own.",
          ],
        },
      },
      {
        path: "currencies", label: "Currencies", permission: "core.view_currency",
        keep: "core.change_currency",
        create: "core.add_currency",
        keywords: "currency base inr usd", load: () => import("../modules/settings/Currencies"),
        detail: () => import("../modules/settings/CurrencyForm"),
        help: {
          what: "The currencies documents may be in, and which one the books are kept in (the base).",
          steps: [
            "New adds a currency: its code, symbol and places.",
            "Exchange rates are kept by day under Exchange rates.",
            "The base currency is not changed once anything is booked.",
          ],
        },
      },
      {
        path: "exchange-rates", label: "Exchange rates", permission: "core.view_exchangerate",
        keep: "core.change_exchangerate",
        create: "core.add_exchangerate",
        keywords: "fx rate forex", load: () => import("../modules/settings/ExchangeRates"),
        detail: () => import("../modules/settings/ExchangeRateForm"),
        help: {
          what: "The rate of each foreign currency against the base, by day: what a foreign document is booked at.",
          steps: [
            "New: the currency, the day and the rate in rupees for one unit.",
            "A document takes the rate standing on its own date; with none standing it says so and is not confirmed.",
            "Correct a wrong rate before documents are posted at it; a posted document keeps the rate it was posted at.",
          ],
        },
      },
      {
        path: "countries", label: "Countries", permission: "core.view_country",
        keep: "core.change_country",
        create: "core.add_country",
        keywords: "country", load: () => import("../modules/settings/Countries"),
        detail: () => import("../modules/settings/CountryForm"),
        help: {
          what: "The countries addresses and parties are in.",
          steps: [
            "New adds a country with its code.",
            "A country in use is kept; correct its name rather than removing it.",
          ],
        },
      },
      {
        path: "units", label: "Units of measure", permission: "core.view_unitofmeasure",
        keep: "core.change_unitofmeasure",
        create: "core.add_unitofmeasure",
        keywords: "uom unit kg pcs conversion", load: () => import("../modules/settings/Units"),
        detail: () => import("../modules/settings/UnitForm"),
        help: {
          what: "Units of measure (kg, pieces, metres) and how one converts to another.",
          steps: [
            "New adds a unit and, where it converts, how many of the stock unit it is.",
            "An item names its stock unit; a document line may be in another unit that converts.",
            "A unit in use is not removed.",
          ],
        },
      },
      {
        path: "charge-types", label: "Charge types", permission: "accounting.view_chargetype",
        keep: "accounting.change_chargetype",
        create: "accounting.add_chargetype",
        keywords: "freight loading surcharge sac", load: () => import("../modules/settings/ChargeTypes"),
        detail: () => import("../modules/settings/ChargeTypeForm"),
        help: {
          what: "Charges a document adds beside its goods (freight, loading), each with its SAC code and accounts.",
          steps: [
            "New: name the charge, its SAC code and the accounts it books to.",
            "Choose it as a line on an order, invoice or bill.",
            "Switch off a charge no longer used rather than removing it.",
          ],
        },
      },
      {
        path: "licences", label: "Licences", permission: "core.view_licence", keep: "core.change_licence",
        create: "core.add_licence",
        keywords: "licence factory consent pollution fire noc stamping metrology boiler renewal calendar lapse",
        load: () => import("../modules/settings/Licences"),
        detail: () => import("../modules/settings/LicenceForm"),
        help: {
          what: "The plant's licences and consents (factory, pollution, fire, stamping) with their renewal days.",
          steps: [
            "New: the licence, its number, who issued it and when it lapses.",
            "The morning checks tell whoever keeps it as the day nears.",
            "Record the renewal as a new period when it is renewed.",
          ],
        },
      },
      {
        path: "tds-sections", label: "TDS sections", permission: "accounting.view_tdssection",
        keep: "accounting.change_tdssection",
        create: "accounting.add_tdssection",
        keywords: "tds 194q 194c 194j rate threshold", load: () => import("../modules/settings/TdsSections"),
        detail: () => import("../modules/settings/TdsSectionForm"),
        help: {
          what: "The Income Tax sections tax is deducted at source under (194C, 194J, 194Q) with their thresholds.",
          steps: [
            "New: the section, what it covers and the threshold above which tax is deducted.",
            "A vendor's tax profile names the section its bills deduct under.",
            "Rates are kept by period under TDS rates.",
          ],
        },
      },
      {
        path: "tds-rates", label: "TDS rates", permission: "accounting.view_tdsrate",
        keep: "accounting.change_tdsrate",
        create: "accounting.add_tdsrate",
        keywords: "tds rate confirm 194q 194c 194j", load: () => import("../modules/settings/TdsRates"),
        detail: () => import("../modules/settings/TdsRateForm"),
        help: {
          what: "The rate each TDS section deducts at, by period and kind of deductee.",
          steps: [
            "New: the section, from which day, and the rate.",
            "A bill deducts at the rate standing on its own date.",
            "A new budget's rate is a new row from its day, not an edit of the old one.",
          ],
        },
      },
      {
        // w3-gst part 2: the days the law sets for paying and filing, and what it charges for TDS late, as dated rows.
        path: "due-dates", label: "Due dates", permission: "accounting.view_duedaterule",
        keep: "accounting.change_duedaterule",
        create: "accounting.add_duedaterule",
        keywords: "due date gstr-1 11th gstr-3b 20th tds 7th 30 april quarterly statement pf esi professional tax advance tax extension notification",
        load: () => import("../modules/gst/DueDates"), detail: () => import("../modules/gst/DueDateForm"),
        help: {
          what: "The day the law sets for paying or filing each obligation, from the first period it applies to.",
          steps: [
            "An extension by notification is a new row from its first period, not an edit.",
            "The Controller confirms it; until then no due is read from it.",
          ],
        },
      },
      {
        path: "tds-figures", label: "TDS figures", permission: "accounting.view_tdsfigure",
        keep: "accounting.change_tdsfigure",
        create: "accounting.add_tdsfigure",
        keywords: "tds interest 1% 1.5% 201(1A) late fee 200 234E dated",
        load: () => import("../modules/accounts/TdsFigures"), detail: () => import("../modules/accounts/TdsFigureForm"),
        help: {
          what: "Interest on TDS deducted or deposited late, and the fee a day on a statement filed late, from the day each applies.",
          steps: ["New: the figure, its day and the section.", "The Controller confirms it; a charge keeps the figure it was worked at."],
        },
      },
      {
        // L14: the GST law's own figures as dated rows, so a notification is a data entry.
        path: "gst-figures", label: "GST figures", permission: "gst.view_gstfigure",
        keep: "gst.change_gstfigure",
        create: "gst.add_gstfigure",
        keywords: "gst interest 18% late fee ceiling notification 19/2021 e-invoice 30 days dated", load: () => import("../modules/gst/GstFigures"),
        detail: () => import("../modules/gst/GstFigureForm"),
        help: {
          what: "The figures the GST law sets from a day: interest on tax paid late, the late fee and its ceilings, the e-invoice window.",
          steps: [
            "New: the figure, the day it applies from, its value and the notification.",
            "The accountant confirms it; until then nothing is worked at it.",
            "A period is worked at the figure standing on each of its days.",
          ],
        },
      },
      {
        path: "gst-rates", label: "GST rates", permission: "gst.view_gstrate",
        keep: "gst.change_gstrate",
        create: "gst.add_gstrate",
        keywords: "gst rate hsn notification 1/2017 dated change", load: () => import("../modules/gst/GstRates"),
        detail: () => import("../modules/gst/GstRateForm"),
        help: {
          what: "The rate the law sets for an HSN from a day. An invoice taxed at another rate is not registered on the portal.",
          steps: [
            "New: the HSN (two to eight digits), the day and the rate.",
            "The accountant confirms it; a rate dated after an invoice never applies to it.",
            "A rate change is a new row from its day, not an edit of the old one.",
          ],
        },
      },
      {
        // The LUT exports are posted under, kept from the office (O239).
        path: "luts", label: "Letters of undertaking", permission: "accounting.view_letterofundertaking",
        keep: "accounting.change_letterofundertaking",
        create: "accounting.add_letterofundertaking",
        keywords: "lut letter of undertaking export igst arn rule 96a", load: () => import("../modules/settings/Luts"),
        detail: () => import("../modules/settings/LutForm"),
        help: {
          what: "The letters of undertaking exports are made under without paying IGST (rule 96A), each for its financial year.",
          steps: [
            "New: the ARN, the day it was filed and the financial year it covers.",
            "An export invoice made under a LUT names it on the invoice.",
            "Without one standing for the year, an export pays IGST.",
          ],
        },
      },
      {
        // A GST return as filed on the portal: what it claimed is not taken back (L21).
        path: "gst-returns-filed", label: "GST returns filed", singular: "GST return filed", permission: "accounting.view_gstreturnfiled",
        create: "accounting.add_gstreturnfiled",
        keywords: "gstr-3b gstr-1 filed arn return", load: () => import("../modules/settings/GstReturnsFiled"),
        detail: () => import("../modules/settings/GstReturnFiledForm"),
        help: {
          what: "The GST returns filed on the portal, each with its ARN: what a return claimed is not taken back.",
          steps: [
            "New: the return, its month and its ARN once it is filed.",
            "A month with a filed return is closed to late documents; they fall into the current month.",
            "A correction goes in the next return, not into the filed one.",
          ],
        },
      },
      {
        // What setup_indian_books seeded, for the accountant to review (O239).
        path: "seeded-defaults", label: "Seeded defaults", permission: "accounting.view_seededdefault",
        keep: "accounting.change_seededdefault",
        keywords: "seeded defaults setup review indian books", load: () => import("../modules/settings/SeededDefaults"),
        detail: () => import("../modules/settings/SeededDefaultForm"),
        help: {
          what: "What setting up the Indian books put in place (accounts, taxes, sections), for the accountant to review.",
          steps: [
            "Read each seeded row and whether it has been reviewed.",
            "Change what does not fit the plant on its own screen.",
            "Mark each one reviewed.",
          ],
        },
      },
      {
        path: "tcs-sections", label: "TCS sections", permission: "accounting.view_tcssection",
        keep: "accounting.change_tcssection",
        create: "accounting.add_tcssection",
        keywords: "tcs 206c 394 scrap section", load: () => import("../modules/settings/TcsSections"),
        detail: () => import("../modules/settings/TcsSectionForm"),
        help: {
          what: "The sections tax is collected at source under (206C, scrap and goods), with their thresholds.",
          steps: [
            "New: the section, what it covers and its threshold.",
            "A customer's tax profile says whether invoices to them collect it.",
            "Rates are kept by period under TCS rates.",
          ],
        },
      },
      {
        // The Reserve Bank's bank rate: three times it is MSME interest (MSMED Act s.16).
        path: "bank-rates", label: "Bank rates", permission: "accounting.view_bankrate",
        keep: "accounting.change_bankrate",
        create: "accounting.add_bankrate",
        keywords: "bank rate rbi msme interest late payment section 16", load: () => import("../modules/settings/BankRates"),
        detail: () => import("../modules/settings/BankRateForm"),
        help: {
          what: "The Reserve Bank's bank rate by day: three times it is the interest owed on a late payment to an MSME vendor.",
          steps: [
            "New: the day and the rate.",
            "The MSME interest report reads the rate standing on each day.",
            "A new rate is a new row from its day.",
          ],
        },
      },
      {
        path: "tcs-rates", label: "TCS rates", permission: "accounting.view_tcsrate",
        keep: "accounting.change_tcsrate",
        create: "accounting.add_tcsrate",
        keywords: "tcs rate confirm scrap", load: () => import("../modules/settings/TcsRates"),
        detail: () => import("../modules/settings/TcsRateForm"),
        help: {
          what: "The rate each TCS section collects at, by period.",
          steps: [
            "New: the section, from which day, and the rate.",
            "An invoice collects at the rate standing on its own date.",
            "A new rate is a new row from its day.",
          ],
        },
      },
      {
        path: "numbering", label: "Document numbering", singular: "numbering sequence", permission: "core.view_documentsequence",
        keep: "core.change_documentsequence",
        create: "core.add_documentsequence",
        keywords: "sequence prefix invoice number series", load: () => import("../modules/settings/DocumentSequences"),
        detail: () => import("../modules/settings/DocumentSequenceForm"),
        help: {
          what: "How each kind of document is numbered (INV-2026-00001), by financial year.",
          steps: [
            "Open a sequence to read its prefix and the next number.",
            "Change the prefix before the year's first document; numbers already given are kept.",
            "Numbers are never reused, even for a cancelled document.",
          ],
        },
      },
      {
        path: "downtime-books", label: "Downtime books", permission: "core.view_downtimebook",
        create: "core.issue_downtimebook",
        keywords: "server down outage paper book manual invoice numbers", load: () => import("../modules/settings/DowntimeBooks"),
        detail: () => import("../modules/settings/DowntimeBookForm"),
        help: {
          what: "Books of numbers set aside for when the server is down, so paper documents carry numbers the system knows.",
          steps: [
            "Issue a book to the person who will write paper documents.",
            "When the server is back, each leaf used is entered as its document; a spoiled leaf is recorded as spoiled.",
            "A book is closed once every leaf is accounted for.",
          ],
        },
      },
      {
        path: "payment-terms", label: "Payment terms", permission: "core.view_paymentterms",
        keep: "core.change_paymentterms",
        create: "core.add_paymentterms",
        keywords: "credit days net discount terms", load: () => import("../modules/settings/PaymentTermsList"),
        detail: () => import("../modules/settings/PaymentTermsForm"),
        help: {
          what: "When a document falls due: in full after so many days, or in instalments.",
          steps: [
            "New: name the terms and add a line for each instalment (its share and its days).",
            "A customer or vendor names their usual terms; a document may name others.",
            "The shares of a term's lines add to 100%.",
          ],
        },
      },
      {
        path: "party-tags", label: "Party tags", permission: "core.view_partytag",
        keep: "core.change_partytag",
        create: "core.add_partytag",
        keywords: "tag group segment", load: () => import("../modules/settings/PartyTags"),
        detail: () => import("../modules/settings/PartyTagForm"),
        help: {
          what: "Tags to group customers and vendors (distributor, export, cement) for narrowing lists.",
          steps: [
            "New: name the tag.",
            "Put tags on a party on its own page.",
            "Narrow any party list by a tag.",
          ],
        },
      },
      {
        path: "taxes", label: "Taxes", permission: "accounting.view_tax",
        keep: "accounting.change_tax",
        create: "accounting.add_tax",
        keywords: "gst cgst sgst igst cess rate", load: () => import("../modules/settings/Taxes"),
        detail: () => import("../modules/settings/TaxForm"),
        help: {
          what: "The taxes a document line may carry (CGST, SGST, IGST at each rate), each with the accounts it books to.",
          steps: [
            "New: the tax, its rate and its accounts.",
            "Taxes are grouped under Tax groups for a line to take at once.",
            "A tax in use on posted documents is not changed: make a new one.",
          ],
        },
      },
      {
        path: "tax-groups", label: "Tax groups", permission: "accounting.view_taxgroup",
        keep: "accounting.change_taxgroup",
        create: "accounting.add_taxgroup",
        keywords: "tax group", load: () => import("../modules/settings/TaxGroups"),
        detail: () => import("../modules/settings/TaxGroupForm"),
        help: {
          what: "Taxes taken together by a line (GST 5% = CGST 2.5% + SGST 2.5%).",
          steps: [
            "New: name the group and choose its taxes.",
            "An item names its usual group; a fiscal position maps it for another state or an export.",
            "Change a group before documents use it.",
          ],
        },
      },
      {
        path: "fiscal-positions", label: "Fiscal positions", permission: "accounting.view_fiscalposition",
        keep: "accounting.change_fiscalposition",
        create: "accounting.add_fiscalposition",
        keywords: "export sez tax mapping", load: () => import("../modules/settings/FiscalPositions"),
        detail: () => import("../modules/settings/FiscalPositionForm"),
        help: {
          what: "How taxes map for a kind of customer or vendor: another state (IGST instead of CGST and SGST), an export, an SEZ.",
          steps: [
            "New: name the position and map each tax to the one it becomes.",
            "A party's tax profile names its position; documents to them map their taxes by it.",
            "Read a document's taxes after choosing the party to see the mapping.",
          ],
        },
      },
      {
        // The day the books opened (O251): an asset typed in and the opening-balance import refuse until it is set.
        path: "books-opening", label: "Books opening", singular: "opening of the books", permission: "accounting.view_booksopening",
        create: "accounting.add_booksopening", keep: "accounting.change_booksopening",
        keywords: "opening day go-live cutover opening balances equity books opened", load: () => import("../modules/settings/BooksOpenings"),
        detail: () => import("../modules/settings/BooksOpeningForm"),
        help: {
          what: "The day the plant's books opened in this system: opening balances and assets are dated on it.",
          steps: [
            "New: the day the books open.",
            "Bring the opening balances in under Bring old records in.",
            "Set it once, before the first opening balance.",
          ],
        },
      },
      {
        // The plant's own registration (it had no door but code; seen on a first installation).
        path: "plant-gst", label: "Plant's GST registration", singular: "GST registration of the plant", permission: "accounting.view_gstsettings",
        create: "accounting.add_gstsettings", keep: "accounting.change_gstsettings",
        keywords: "gstin own registration state b2cl e-invoice irn eway sac", load: () => import("../modules/settings/PlantGstRegistrations"),
        detail: () => import("../modules/settings/PlantGstRegistrationForm"),
        help: {
          what: "The plant's own GST registration: its GSTIN, state, and its e-invoice and e-way bill settings.",
          steps: [
            "New: the GSTIN, the legal name as registered and the state.",
            "Every tax invoice, return and e-invoice names this GSTIN.",
            "A new registration from a day is a new row; documents keep the one they were issued under.",
          ],
        },
      },
      {
        path: "gst-registrations", label: "GST registrations", permission: "accounting.view_partytaxprofile",
        keep: "accounting.change_partytaxprofile",
        create: "accounting.add_partytaxprofile",
        keywords: "gstin registered composition sez unregistered exempt", load: () => import("../modules/settings/GstRegistrations"),
        detail: () => import("../modules/settings/GstRegistrationForm"),
        help: {
          what: "Each customer's and vendor's GST registration: GSTIN, whether registered, composition or SEZ, and their state.",
          steps: [
            "New: the party, their GSTIN and what kind of registration it is.",
            "Their documents take CGST and SGST or IGST from their state against the plant's.",
            "Correct a wrong GSTIN before invoicing them.",
          ],
        },
      },
      {
        path: "letterhead", label: "Logo and letterhead", permission: "core.view_company",
        keep: "core.change_company",
        keywords: "logo letterhead print pdf header picture brand", load: () => import("../views/Letterhead"),
        help: {
          what: "The logo every printed document carries at its head, beside the company's name, address and GSTIN.",
          steps: [
            "Choose the logo: a PNG or JPEG picture of up to 1 MB.",
            "Every PDF the system prints carries it from then on: invoices, orders, challans, payslips.",
            "Take the logo off to print without one; a logo once used stays on file for the documents that printed it.",
          ],
        },
      },
      {
        path: "rules", label: "Rules", permission: "core.view_rule",
        keep: "core.change_rule",
        create: "core.add_rule",
        keywords: "rule automation workflow when then notify set field follow-up trigger", load: () => import("../views/Rules"),
        detail: () => import("../views/RuleForm"),
        help: {
          what: "Rules the plant sets itself: when something happens to a kind of record and a condition holds, tell someone, set a field or plan a follow-up.",
          steps: [
            "New: choose the kind of record and what happens to it (made, posted, or a field changes).",
            "Add conditions it must meet, and what to do: tell a role, set a field (from those a list may set in bulk) or plan a follow-up for a person.",
            "Switch a rule off to stop it; each time it ran is kept on its page.",
            "A change a rule makes does not set off rules, so rules never chase each other.",
          ],
        },
      },
      {
        path: "approval-stages", label: "Approval stages", permission: "core.view_approvalstage",
        keep: "core.change_approvalstage",
        create: "core.add_approvalstage",
        keywords: "approval stage level multi-level sign off role amount", load: () => import("../views/ApprovalStages"),
        detail: () => import("../views/ApprovalStageForm"),
        help: {
          what: "Approval in stages for a kind of document: each stage a role, asked from an amount or on a condition, in order.",
          steps: [
            "New: choose the kind of document, the stage's order, its role and from what amount it is asked.",
            "A stage with no amount is asked only of a document that needs approval anyway (its policy, or a stage from an amount); from 0.00 it is asked of every one.",
            "A document that reaches a stage waits for someone in its role; nobody approves what they raised or changed, nor two stages of one document.",
            "A change to the document after a stage is approved asks every stage again.",
            "Switch a stage off rather than changing it once documents have been approved under it.",
          ],
        },
      },
      {
        // The WhatsApp templates as approved, which rules send (apps/core/whatsapp.py, w3-portal).
        path: "whatsapp-templates", label: "WhatsApp templates", permission: "core.view_whatsapptemplate",
        keep: "core.change_whatsapptemplate", create: "core.add_whatsapptemplate",
        keywords: "whatsapp template message approved meta invoice reminder order dispatched",
        load: () => import("../views/WhatsAppTemplates"), detail: () => import("../views/WhatsAppTemplateForm"),
        help: {
          what: "The message templates WhatsApp approved for the plant: what a rule may send to a customer's people.",
          steps: [
            "New: the template's name and language exactly as approved, and its body with its places {{1}}, {{2}} and so on.",
            "A rule (Settings > Rules, then: Send a WhatsApp message) says when it is sent, to whose people, and what fills each place.",
            "Once sent, a template keeps its name, language and body: switch it off and make another.",
          ],
        },
      },
    ],
  },
];

export function screenUrl(module: Module, screen: Screen): string {
  return `/${module.key}/${screen.path}`;
}

/**
 * Where one record of a kind opens (`model` as the server names it, "sales.salesorder"): the page of the first
 * screen that reads that kind and has a page for one record, offered before hidden. The server links a record as
 * /open/<model>/<id> (apps/core/rules.py, record_link) and the route of that name comes here: it knows the kinds,
 * not the screens, and built /sales/sales-orders/1 from the API's path, which no screen is at (review of w2-plat,
 * F5). Null where no screen has a page for the kind.
 */
export function recordUrl(model: string, id: string): string | null {
  const [app, name] = model.split(".");
  if (!app || !name || !/^\d+$/.test(id)) return null;
  const permission = `${app}.view_${name}`;
  const found = MODULES.flatMap((module) => module.screens.map((screen) => ({ module, screen })))
    .filter(({ screen }) => screen.permission === permission && screen.detail)
    .sort((a, b) => Number(Boolean(a.screen.hidden)) - Number(Boolean(b.screen.hidden)))[0];
  return found ? `${screenUrl(found.module, found.screen)}/${id}` : null;
}
