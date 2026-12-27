from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

CRUD = ("add", "change", "delete", "view")


def crud(app_label, model, actions=CRUD):
    return [f"{app_label}.{action}_{model}" for action in actions]


def view(app_label, *models):
    return [f"{app_label}.view_{model}" for model in models]


def full(app_label, *models):
    return [name for model in models for name in crud(app_label, model)]


# What every office role reads to do anything at all: the units, the
# currencies, the parties, the items and where they are kept. Reading
# took no permission until the review; now it does, and a rep who cannot
# see an item cannot put it on an order.
REFERENCE = [
    *view("core", "currency", "exchangerate", "unitofmeasure", "country", "party",
          "address", "contact", "paymentterms", "paymenttermsline", "company"),
    *view("inventory", "item", "itemunit", "warehouse", "lot"),
    *view("accounting", "account", "tax", "taxgroup", "fiscalposition", "partytaxprofile", "costcentre"),
    # Which custom fields a screen shows: read by every role that opens a record.
    *view("core", "customfield"),
]

# What anyone on the floor or planning it reads: how things are made.
HOW_IT_IS_MADE = [
    *view("manufacturing", "bagspecification", "fabricspecification", "tapespecification",
          "filmspecification", "linerspecification", "bagcoatingline", "billofmaterials",
          "bomcomponent", "bombyproduct", "bomsubstitute", "routing", "routingoperation",
          "alternaterouting", "workcentre", "machine", "shift", "tool", "toolrenewal", "printdesign",
          "productiontarget", "equipment", "photocheck",
          "coretype", "scrapreason", "downtimereason", "setupfamily", "changeoverrule", "packingline",
          "machineposition"),
]


# Roles are built around segregation of duties: the people who prepare
# documents are not automatically the people who can post them to the
# ledger or to stock.
ROLES = {
    "Bookkeeper": [
        # They keep the ledger, the inventory account included, so they see the stock figures behind it:
        # an item's standard cost, a run's costs, what stock is worth (O348, decided in g23b).
        "inventory.view_stock_value",
        # And read the stock ledger and the runs, to tie stock and work in progress to the ledger: the
        # stock-value reports read the ledger, a run's costs are on the run (O376, decided in g23b).
        # Read only: no movement, run or posting of either is theirs.
        "inventory.view_stockmovement", "manufacturing.view_workorder",
        # Pays approved expense claims: one journal each, from the cash or bank account chosen.
        *view("hr", "expenseclaim", "expenseline"),
        "hr.view_every_expenseclaim", "hr.pay_expenseclaim",
        *crud("accounting", "costcentre"),
        # Sees which months are closed and what was budgeted; keeps the
        # schedules of recurring entries, which run as drafts for the
        # controller to post.
        *view("accounting", "accountingperiod", "budget", "budgetline", "booksopening"),
        *crud("accounting", "recurringjournal"),
        *crud("accounting", "recurringjournalline"),
        *REFERENCE,
        *crud("assets", "fixedasset", actions=("view",)),
        *crud("assets", "depreciationentry", actions=("view",)),
        # deliberately NOT assets.dispose_fixedasset: writing an asset off
        # the books is a Controller decision.
        # Keys in the days each machine worked double or triple shift, from the shift record, before the month's
        # depreciation run (Schedule II); reads the lives it is charged at.
        *crud("assets", "shiftworking"),
        *view("assets", "usefullifeclass", "usefullife", "categorylife"),
        *crud("accounting", "bankstatement", actions=("add", "change", "view")),
        *crud("accounting", "bankstatementline", actions=("add", "change", "view")),
        # What was outstanding at a bank's cut-off, listed as the statements are keyed in (O615).
        *crud("accounting", "bankcutoffitem", actions=("add", "change", "view")),
        # deliberately NOT accounting.close_bankstatement: whoever keys the
        # statement in should not also be the one who signs it off.
        # Matching a line is naming the payment it is.
        *view("accounting", "payment"),
        *crud("accounting", "account"),
        *crud("accounting", "journalentry"),
        *crud("accounting", "journalline"),
        # deliberately NOT accounting.post_journalentry
    ],
    "Controller": [
        # Sales orders, read only, and with them each order's margin (O352, decided by the owner on 22 November 2026):
        # the cost is in the books the Controller reads. Approving, changing and confirming stay with sales.
        *view("sales", "salesorder", "salesorderline"),
        # The plant's own GST registration, a setting of the books (it had no door but code; seen on a first
        # installation). The GST Officer reads it.
        *crud("accounting", "gstsettings", actions=("add", "change", "view")),
        # The day the books opened and the account opening balances stand against (O251): set before an asset is
        # typed in or the old system's balances imported, both of which refuse until it is.
        *crud("accounting", "booksopening", actions=("add", "change", "view")),
        *view("quality", "instrument"),
        "quality.set_weighbridge",
        # They keep the ledger, the inventory account included, so they see the stock figures behind it:
        # an item's standard cost, a run's costs, what stock is worth (O348, decided in g23b).
        "inventory.view_stock_value",
        # And read the stock ledger and the runs, to tie stock and work in progress to the ledger: the
        # stock-value reports read the ledger, a run's costs are on the run (O376, decided in g23b).
        # Read only: no movement, run or posting of either is theirs.
        "inventory.view_stockmovement", "manufacturing.view_workorder",
        # The LUT exports are posted under, and what setup seeded for review (O239).
        *full("accounting", "letterofundertaking"),
        *crud("accounting", "seededdefault", actions=("view", "change")),
        *view("hr", "expenseclaim", "expenseline"),
        "hr.view_every_expenseclaim", "hr.pay_expenseclaim",
        # Reads whether the books agree with themselves and the server is
        # well; the errors people hit, and what was done about each.
        "core.check_health", "core.view_servererror", "core.change_servererror",
        *crud("core", "customfield"),
        *crud("accounting", "costcentre"),
        # Closes the month and reopens it; sets the budgets; keeps and
        # runs the recurring entries.
        *crud("accounting", "accountingperiod"),
        "accounting.close_accountingperiod",
        # Restates the foreign balances at the period end, and voids a restatement (g24).
        *view("accounting", "restatement", "restatementline", "restatementrate"),
        "accounting.post_restatement",
        # Keeps the Income-tax depreciation schedule beside the books and files it; confirms its rates (g24).
        *full("assets", "taxblock", "taxblockrate", "taxblockopening"),
        *view("assets", "taxdepreciationyear"),
        "assets.file_taxdepreciationyear", "assets.confirm_taxblockrate",
        *view("assets", "fixedasset", "assetcategory", "depreciationentry"),
        *crud("accounting", "budget"),
        *crud("accounting", "budgetline"),
        *crud("accounting", "recurringjournal"),
        *crud("accounting", "recurringjournalline"),
        *REFERENCE,
        *crud("accounting", "account"),
        *crud("accounting", "journalentry"),
        *crud("accounting", "journalline"),
        "accounting.post_journalentry",
        *crud("core", "currency"),
        *crud("core", "exchangerate"),
        *crud("core", "paymentterms"),
        *crud("core", "paymenttermsline"),
        *crud("core", "documentsequence"),
        # The books of numbers set aside for when the server is down: issued by the Controller (g117).
        *crud("core", "downtimebook", actions=("view",)), "core.issue_downtimebook",
        *crud("core", "spoiledleaf", actions=("view",)),
        *crud("core", "licence"),
        *crud("core", "company", actions=("change", "view")),
        # Approval in stages (L10): which role approves each stage of a kind of document, from what amount.
        *full("core", "approvalstage"),
        # The plant's rules (L10): when something happens to a record, tell a role, set a field or plan a follow-up.
        *full("core", "rule"), *view("core", "rulerun"),
        # Where a stock adjustment reason books is the accountant's to say (O324).
        *crud("inventory", "adjustmentreason", actions=("add", "change", "view")),
        # Go-live: the old system's records, through the screen or the
        # command. Posts invoices and confirms orders, so the controller's.
        "core.import_records",
        # Reads who may sign in, and as what; HR keeps it.
        "auth.view_user", "auth.view_group",
        # Reference data the books depend on: where parties are and how
        # they are grouped, and what quantities are counted in.
        *full("core", "country", "partytag", "unitofmeasure"),
        *crud("accounting", "tax"),
        # The rates a quotation costs at and the standards stock is valued
        # at: cost, so the controller's, not the salesman's who quotes.
        *full("manufacturing", "materialrate", "stagerate", "quotepolicy", "costversion",
              "standardcost"),
        *crud("manufacturing", "costsheet", actions=("add", "delete", "view")),
        *crud("manufacturing", "manufacturingsettings", actions=("change", "view")),
        *crud("accounting", "taxgroup"),
        *crud("accounting", "chargetype"),
        *crud("accounting", "tdssection"),
        *crud("accounting", "tdsrate"),
        "accounting.confirm_tdsrate",
        *crud("accounting", "bankrate"),
        "accounting.confirm_bankrate",
        *crud("accounting", "tcssection"),
        *crud("accounting", "tcsrate"),
        "accounting.confirm_tcsrate",
        # The GST figures and rates the law sets from a day (L14), kept and confirmed as TDS rates are.
        *crud("gst", "gstfigure"), "gst.confirm_gstfigure",
        *crud("gst", "gstrate"), "gst.confirm_gstrate",
        *crud("accounting", "tcsdeclaration", actions=("add", "change", "view")),
        # A buyer's lower-collection certificate, kept as its declarations are (O619).
        *crud("accounting", "tcscertificate", actions=("add", "change", "view")),
        *view("sales", "tcscollection"),
        *crud("sales", "tcschallan", actions=("add", "view")),
        # TDS: what customers deducted, confirmed against Form 26AS; what
        # the company deducted and paid over, read for the return.
        *crud("sales", "customertds", actions=("add", "change", "view")),
        *view("purchasing", "tdsdeduction", "tdschallan"),
        # The year-end add-back for vendors paid late (43B(h)) is read off
        # the bills and their orders.
        *view("purchasing", "bill", "purchaseorder"),
        *crud("accounting", "fiscalposition"),
        *crud("accounting", "fiscalpositiontaxmapping"),
        *crud("accounting", "partytaxprofile"),
        *crud("accounting", "payment"),
        "accounting.post_payment",
        *view("core", "partybankaccount"),
        "core.confirm_partybankaccount",
        # The amounts above which a purchase order waits for the Purchase Manager: kept by whoever neither
        # approves nor raises orders (the review panel, g98). The roles a tier names, to choose one.
        *crud("purchasing", "purchaseapprovalpolicy"),
        *crud("purchasing", "approvaltier"),
        "auth.view_group",
        # Payroll: posts what the Payroll Officer worked out, pays it, and
        # pays PF, ESI and tax over.
        *view("hr", "employee", "paycomponent", "paycomponentslab", "employeecompensation",
              "payrun", "payslip", "payslipline"),
        "hr.post_payrun",
        *crud("hr", "statutoryremittance", actions=("add", "delete", "view")),
        # Pays the run's bank file and takes a returned transfer back; pays an advance out and records it
        # against its payment (reading the payments is the ledger's), and voids it with its payment.
        *view("hr", "employeepaydetails", "statutoryfigure", "salarytransfer", "minimumwage",
              "salarytaxschedule", "employeetaxyear"),
        # The law's figures (statutory, minimum wages, professional tax and welfare fund schedules, the salary
        # tax schedules): the Payroll Officer loads and types them, the Controller confirms them before anything
        # posts at them.
        "hr.confirm_statutoryfigure", "hr.confirm_minimumwage", "hr.confirm_salarytaxschedule",
        "hr.relink_paycomponent",
        # Where a person's pay goes, entered by payroll (or a go-live file): confirmed by someone else (g101).
        "hr.confirm_employeepaydetails",
        *crud("hr", "salaryadvance", actions=("add", "change", "view")),
        *crud("hr", "salarytransferfile", actions=("add", "delete", "view")),
        "hr.void_salaryadvance",
        # What a leaver was left owing (O215): the money paid back, recorded against its payment as an
        # advance is, and giving up on the rest, an expense decision like any receivable written off.
        *crud("hr", "shortfallsettlement", actions=("add", "view")),
        # The year's bonus (known limit 19): declared, which books owed less accrued, and voided, by whoever
        # posts the pay runs it is worked out on.
        *crud("hr", "bonusdeclaration", actions=("add", "view")), *view("hr", "bonusdeclarationline"),
        "hr.void_bonusdeclaration",
        # Gratuity paid to a leaver: recorded against the payment that paid it, as an advance is.
        *crud("hr", "gratuitypayout", actions=("add", "view")), "hr.void_gratuitypayout",
        # A leaver's full-and-final settlement (L34): posted, paid and voided, as the gratuity payout is.
        *crud("hr", "fullandfinalsettlement", actions=("add", "view")), "hr.void_fullandfinalsettlement",
        "hr.pay_fullandfinalsettlement", *view("hr", "settlementrecovery"),
        "hr.write_off_shortfall",
        "hr.void_shortfallsettlement",
        *crud("assets", "assetcategory"),
        *crud("assets", "fixedasset"),
        *crud("assets", "depreciationentry", actions=("view",)),
        "assets.dispose_fixedasset",
        # Schedule II: Part C's lives, each category's life and its changes, and the shift record.
        *full("assets", "usefullifeclass", "usefullife", "categorylife", "shiftworking"),
        *crud("accounting", "bankstatement"),
        *crud("accounting", "bankstatementline"),
        *crud("accounting", "bankcutoffitem"),
        "accounting.close_bankstatement",
        # Giving up on a receivable is an expense decision, so it sits with
        # the Controller and not with the people who booked or chased the
        # sale. An AR Manager who can both invoice and write off can make
        # any receivable disappear.
        *crud("sales", "invoicewriteoff"),
        *crud("sales", "depositapplication", actions=("view",)),
        "sales.write_off_invoice",
        # Which it cannot do without reading the invoice.
        *view("sales", "invoice", "invoiceline"),
    ],
    "Sales Rep": [
        *REFERENCE,
        *crud("sales", "salesorder"),
        *crud("sales", "salesorderline"),
        *crud("sales", "invoice"),
        *crud("sales", "invoiceline"),
        *crud("core", "party", actions=("add", "change", "view")),
        *crud("core", "address", actions=("add", "change", "view")),
        *crud("core", "contact", actions=("add", "change", "view")),
        *crud("core", "paymentterms", actions=("view",)),
        *crud("sales", "pricelist", actions=("view",)),
        *crud("sales", "pricelistitem", actions=("view",)),
        *crud("sales", "itemsalesterms", actions=("view",)),  # how an item bills and ships (L22, w2-sal)
        *view("sales", "returninspection"),  # what came back and was found fit (O721, w2-sal)
        *crud("accounting", "chargetype", actions=("view",)),
        *crud("sales", "approvalpolicy", actions=("view",)),
        # deliberately NOT sales.approve_order: a rep cannot sign off
        # their own discount.
        *crud("sales", "customerprofile", actions=("view",)),
        # What went to their customers and who signed for it (O558, decided 22 November 2026): read only, and only
        # their own customers' (CustomerScopedMixin), as their orders and invoices are. Shipping is the stores'.
        *view("sales", "delivery", "deliveryline"),
        *crud("sales", "quotation"),
        *crud("sales", "quotationline"),
        *view("sales", "salesteam", "salestarget"),
        *view("manufacturing", "costsheet"),
        # A rep books their customer's schedule, index clause and supplied
        # material on the orders they took; billing the variation is accounts'.
        *full("sales", "calloff", "pricevariationclause", "supplieditem"),
        *view("sales", "priceindex", "priceindexvalue"),
        # Before the order: the rep's own leads, opportunities and calls; campaigns are the manager's.
        *full("sales", "lead", "opportunity", "activity"),
        *view("sales", "campaign"),
        # deliberately NOT sales.post_invoice
    ],
    # The reps' manager (the review panel's sales seat, g103): every customer, the reps' discounts and margin floor
    # signed off, the team's targets, the price lists and campaigns. Not the money: posting an invoice, taking a
    # payment and letting a load past a customer's credit stay with accounts.
    "Sales Manager": [
        *REFERENCE,
        *crud("sales", "salesorder"),
        *crud("sales", "salesorderline"),
        *view("sales", "invoice", "invoiceline", "delivery", "deliveryline"),
        *crud("core", "party", actions=("add", "change", "view")),
        *crud("core", "address", actions=("add", "change", "view")),
        *crud("core", "contact", actions=("add", "change", "view")),
        *crud("core", "paymentterms", actions=("view",)),
        *crud("sales", "pricelist"),
        *crud("sales", "pricelistitem"),
        *crud("sales", "itemsalesterms"),  # how an item bills and ships (L22, w2-sal)
        *view("sales", "returninspection"),  # what came back and was found fit (O721, w2-sal)
        *crud("accounting", "chargetype", actions=("view",)),
        *crud("sales", "approvalpolicy", actions=("view",)),
        "sales.approve_order",
        *crud("sales", "customerprofile", actions=("view",)),
        *crud("sales", "quotation"),
        *crud("sales", "quotationline"),
        *crud("manufacturing", "costsheet", actions=("view",)),
        *crud("sales", "salesrep"),
        *crud("sales", "salesteam"),
        *crud("sales", "salestarget"),
        *crud("sales", "commissionplan", actions=("view",)),
        *full("sales", "lead", "opportunity", "activity", "campaign"),
        *full("sales", "calloff", "pricevariationclause", "supplieditem"),
        *view("sales", "priceindex", "priceindexvalue"),
        # Customers' people on the portal: given an account, invited, closed and reopened (w3-portal).
        *crud("portal", "portalaccount", actions=("add", "change", "view")),
        "portal.close_portalaccount",
        # deliberately NOT sales.post_invoice, accounting.post_payment or sales.release_credit
    ],
    "AR Manager": [
        *REFERENCE,
        # Who at each customer reads their statement on the portal (w3-portal); the Sales Manager keeps them.
        *view("portal", "portalaccount"),
        *full("sales", "lead", "opportunity", "activity", "campaign"),
        *crud("sales", "salesorder"),
        *crud("sales", "salesorderline"),
        *crud("sales", "invoice"),
        *crud("sales", "invoiceline"),
        *crud("sales", "invoicepayment"),
        # What a customer's remittance says it deducted; confirming it in
        # Form 26AS is the Controller's.
        *crud("sales", "customertds", actions=("add", "view")),
        *view("accounting", "tdssection", "tdsrate"),
        *view("accounting", "tcssection", "tcsrate"),
        *crud("accounting", "tcsdeclaration", actions=("add", "change", "view")),
        # A buyer's lower-collection certificate, kept as its declarations are (O619).
        *crud("accounting", "tcscertificate", actions=("add", "change", "view")),
        *view("sales", "tcscollection"),
        *crud("sales", "tcschallan", actions=("add", "view")),
        # Complaints are settled in money here, so read.
        *view("manufacturing", "complaint", "correctiveaction"),
        *crud("sales", "pricelist"),
        *crud("sales", "pricelistitem"),
        *crud("accounting", "chargetype"),
        *crud("sales", "approvalpolicy"),
        *crud("sales", "customerprofile"),
        # A load the customer's credit refuses goes only on their word, given beforehand and saying why; the stores
        # ship it (g115). They read the load to let it go, and do not post it.
        *view("sales", "delivery", "deliveryline"),
        "sales.release_credit",
        # An invoice the customer disputes is held out of the reminders until they settle it (g116).
        "sales.dispute_invoice",
        # The paper invoices written from a downtime book are entered back by accounts, a spoiled leaf with them
        # (g117).
        *crud("core", "downtimebook", actions=("view",)),
        *crud("core", "spoiledleaf", actions=("view",)),
        # Accounts opens a customer's account as a rep does, terms and all, in one form.
        *crud("core", "party", actions=("add", "change", "view")),
        *crud("core", "address", actions=("add", "change", "view")),
        *crud("core", "contact", actions=("add", "change", "view")),
        *crud("sales", "quotation"),
        *crud("sales", "quotationline"),
        *crud("manufacturing", "costsheet", actions=("add", "delete", "view")),
        *crud("sales", "dunninglevel"),
        *crud("sales", "commissionplan"),
        *crud("sales", "salesrep"),
        *crud("sales", "salesteam"),
        *crud("sales", "salestarget"),
        *crud("sales", "recurringinvoice"),
        *crud("sales", "recurringinvoiceline"),
        *crud("sales", "dunningnotice", actions=("view",)),
        # The terms a contract carries past its price: the polymer index it
        # moves with, the customer's schedule, the material they send.
        *full("sales", "priceindex", "priceindexvalue", "pricevariationclause", "pricevariationbill",
              "calloff", "supplieditem"),
        *crud("sales", "invoicewriteoff", actions=("view",)),
        *crud("sales", "depositapplication", actions=("view",)),
        *crud("accounting", "payment"),
        "sales.post_invoice",
        "sales.approve_order",
        "accounting.post_payment",
        # Records the portal's cancellation of an IRN, which posts the full credit note (review F8).
        *view("gst", "einvoice"),
    ],
    "Purchasing Clerk": [
        *REFERENCE,
        # The supplier's certificate of analysis on what was bought (L28): read, not recorded.
        *view("quality", "suppliercertificate", "suppliercertificateline"),
        *crud("purchasing", "purchaseorder"),
        *crud("purchasing", "purchaseorderline"),
        *crud("purchasing", "bill"),
        *crud("purchasing", "billline"),
        # Freight or packing a vendor charges, added to an order or a bill from its add row (O495).
        *crud("accounting", "chargetype", actions=("view",)),
        *crud("core", "party", actions=("add", "change", "view")),
        *crud("core", "address", actions=("add", "change", "view")),
        *crud("core", "contact", actions=("add", "change", "view")),
        *crud("core", "partybankaccount", actions=("add", "change", "view")),
        *crud("core", "paymentterms", actions=("view",)),
        *crud("purchasing", "requestforquotation"),
        *crud("purchasing", "rfqline"),
        *crud("purchasing", "rfqinvitation"),
        *crud("purchasing", "rfqquote"),
        *crud("purchasing", "reorderrule"),
        *crud("purchasing", "budget", actions=("view",)),
        *crud("purchasing", "vendorprice", actions=("view",)),
        *crud("purchasing", "receivingtolerance", actions=("view",)),
        *crud("purchasing", "purchaserequisition", actions=("change", "view")),
        *crud("purchasing", "purchaserequisitionline", actions=("view",)),
        *crud("purchasing", "blanketorder"),
        *crud("purchasing", "blanketorderline"),
        *crud("purchasing", "purchaseapprovalpolicy", actions=("view",)),
        *crud("purchasing", "billpayment", actions=("view",)),
        # deliberately NOT purchasing.approve_purchaseorder: a buyer
        # cannot sign off their own spend.
        *crud("purchasing", "prepaymentapplication", actions=("view",)),
        # deliberately NOT purchasing.post_bill, and no payment allocation:
        # whoever raises the bill must not also be able to pay it.
    ],
    "AP Manager": [
        *REFERENCE,
        *crud("purchasing", "purchaseorder"),
        *crud("purchasing", "purchaseorderline"),
        *crud("purchasing", "bill"),
        *crud("purchasing", "billline"),
        *crud("accounting", "chargetype", actions=("view",)),
        *crud("purchasing", "requestforquotation"),
        *crud("purchasing", "rfqline"),
        *crud("purchasing", "rfqinvitation"),
        *crud("purchasing", "rfqquote"),
        *crud("purchasing", "landedcostapplication", actions=("view",)),
        *crud("purchasing", "reorderrule"),
        *crud("purchasing", "budget"),
        *crud("purchasing", "vendorprice"),
        *crud("purchasing", "purchaserequisition"),
        *crud("purchasing", "purchaserequisitionline"),
        *crud("purchasing", "blanketorder"),
        *crud("purchasing", "blanketorderline"),
        # Pays, so approves nothing it pays: an order's approval and a requisition's decision are the Purchase
        # Manager's, the limits they are given under the Controller's (the review panel, g98). Reads the limits.
        *view("purchasing", "purchaseapprovalpolicy", "approvaltier"),
        *crud("purchasing", "billpayment"),
        *crud("purchasing", "prepaymentapplication", actions=("view",)),
        *crud("accounting", "payment"),
        "purchasing.post_bill",
        "accounting.post_payment",
        # A vendor's bank account another person entered or changed, read and confirmed before it is paid into.
        *view("core", "partybankaccount"),
        "core.confirm_partybankaccount",
        # A transporter's freight bill is matched to the deliveries it carried.
        *view("sales", "delivery"),
        # The supplier's goods objected to in writing move an MSME bill's
        # day; the letter often comes through accounts (O179).
        *view("purchasing", "goodsreceipt"),
        "purchasing.object_goodsreceipt",
        # Tax deducted from what vendors are paid, and paid over by challan.
        *crud("purchasing", "tdsdeduction", actions=("add", "view")),
        *crud("purchasing", "tdschallan", actions=("add", "view")),
        *crud("gst", "gstcashpayment", actions=("add", "view")),
        # The voucher is issued with the payment, by whoever pays (s.31(3)(g)).
        *crud("gst", "paymentvoucher", actions=("add", "view")),
        *view("accounting", "tdssection", "tdsrate", "bankrate"),
        *view("purchasing", "weightclaim"),
        # Import accounting (L21): the bill of entry is booked and voided here, its duty paid like any bill.
        *crud("purchasing", "billofentry", actions=("add", "change", "delete", "view")),
        *crud("purchasing", "billofentryline", actions=("change", "delete", "view")),
        "purchasing.post_billofentry",
        *crud("purchasing", "customsvaluationdefault", actions=("add", "change", "view")),
        *view("purchasing", "goodsreceiptline", "purchaseratecontract", "ratedifferencenote", "ratedifferenceline"),
        *view("accounting", "gstreturnfiled"),
    ],
    "Warehouse Staff": [
        *REFERENCE,
        *view("sales", "returninspection"),  # what came back and was found fit (O721, w2-sal)
        *crud("inventory", "warehouse", actions=("view",)),
        *crud("inventory", "item", actions=("view",)),
        *view("inventory", "stockmovement"),
        *crud("purchasing", "goodsreceipt"),
        *crud("purchasing", "goodsreceiptline"),
        *crud("purchasing", "receiptinspection", actions=("view",)),
        "purchasing.post_goodsreceipt",
        "purchasing.object_goodsreceipt",
        *crud("sales", "delivery"),
        *crud("sales", "deliveryline"),
        "sales.post_delivery",
        # A receipt or a delivery names the weighbridge slip of its truck.
        *view("inventory", "gatevisit", "weighing"),
        # A new batch is named as it comes in.
        *crud("inventory", "lot", actions=("add", "change", "view")),
        # What to receive against and what to ship.
        *view("purchasing", "purchaseorder", "purchaseorderline"),
        *view("sales", "salesorder", "salesorderline"),
        *view("inventory", "stockmovement", "stockposition", "storagebin"),
        # Counting the shelf and moving stock between warehouses is the
        # store's work; posting a count's differences is not (Stores Manager).
        *crud("inventory", "stockcount", actions=("add", "view")),
        *crud("inventory", "stockcountline", actions=("add", "change", "delete", "view")),
        *crud("inventory", "stocktransfer", actions=("add", "change", "view")),
        *full("inventory", "stocktransferline"),
        *view("inventory", "stockadjustment", "stockadjustmentline", "adjustmentreason",
              "stockreservation"),
        # Stores issues material to a run and takes back what comes back from it, and voids either (O431):
        # an issue's reverse is a return (a MaterialIssue the other way) or its void, both the store's.
        *full("manufacturing", "materialissue", "materialissueline"),
        *view("manufacturing", "workorder", "workorderoperation"),
    ],
    # Whoever posts what the shelf was found to hold, and writes stock on
    # or off for a reason: the store's head, not the person who counted.
    "Stores Manager": [
        *REFERENCE,
        *view("inventory", "stockmovement", "stockposition", "stockreservation"),
        "inventory.view_stock_value",
        *full("inventory", "stockcount", "stockcountline", "stocktransfer", "stocktransferline",
              "stockadjustment", "stockadjustmentline", "storagebin"),
        *crud("inventory", "adjustmentreason", actions=("add", "change", "view")),
        *crud("sales", "returninspection", actions=("add", "change", "view")),  # returns inspected (O721, w2-sal)
        *crud("inventory", "lot", actions=("add", "change", "view")),
        # The item master and where it is kept: nobody else made an item
        # or a warehouse from the office before these screens.
        *crud("inventory", "item", actions=("add", "change", "view")),
        *view("accounting", "tcssection"),
        *full("inventory", "itemunit", "warehouse", "itemtemplate", "itemattribute", "itemattributevalue"),
        *view("purchasing", "goodsreceipt", "purchaseorder"),
        *view("sales", "delivery", "salesorder"),
        # Material out to a job worker and the customer's own material in
        # and back: stock that moves without being bought or sold.
        *full("manufacturing", "jobworkchallan", "jobworkline", "jobworkloss",
              "customermaterialreceipt", "customermaterialreceiptline",
              "customermaterialreturn", "customermaterialreturnline"),
        *view("manufacturing", "workorder", "workorderoperation"),
        # The store's head issues and takes back material as the store does (O431).
        *full("manufacturing", "materialissue", "materialissueline"),
        # Told when a batch is held for the Quality Manager: the to-do opens the inspection.
        *view("quality", "inspection", "reading"),
        # The gate: passes signed off before the vehicle leaves, and a weight typed when the scale cannot.
        *view("inventory", "gatevisit", "weighing", "gatepass", "gatepassline", "gatepassreturn"),
        "inventory.approve_gatepass",
        *crud("inventory", "weighing", actions=("change",)),
        "inventory.type_weight",
        # A truck out without its delivery papers, on the Stores Manager's word and reason, listed next morning.
        "inventory.change_gatevisit",
        "inventory.release_without_papers",
    ],
    # -- the gate (L17, L18) ---------------------------------------------
    # The guard records vehicles in and out, weighs them, writes the passes and takes back what returns.
    # Nothing priced: no item master, no asset register, no parties (a pass names items and assets
    # through its own pickers, by code and name), and no typed weight (the Stores Manager's).
    "Security Guard": [
        *crud("inventory", "gatevisit", actions=("add", "change", "view")),
        *crud("inventory", "weighing", actions=("add", "change", "view")),
        *crud("inventory", "gatepass", actions=("add", "change", "view")),
        *full("inventory", "gatepassline"),
        *crud("inventory", "gatepassreturn", actions=("add", "change", "view")),
    ],
    # Who raises a claim for goods short on the weighbridge and settles it, by a debit note on the
    # supplier's bill or a recovery from the transporter.
    "Purchase Manager": [
        *REFERENCE,
        # Approves what is bought and decides requisitions, and pays nothing (the review panel, g98): the AP
        # Manager pays, under limits the Controller keeps.
        "purchasing.approve_purchaseorder",
        "purchasing.decide_purchaserequisition",
        *view("purchasing", "purchaserequisition", "purchaserequisitionline", "purchaseapprovalpolicy",
              "approvaltier"),
        # The supplier's certificate of analysis on what was bought (L28): read, not recorded.
        *view("quality", "suppliercertificate", "suppliercertificateline"),
        *view("purchasing", "purchaseorder", "purchaseorderline", "goodsreceipt", "goodsreceiptline", "bill",
              "billline"),
        *crud("purchasing", "weightclaim", actions=("add", "change", "view")),
        "purchasing.settle_weightclaim",
        # How far over or short each item may arrive, and from which vendor (O733): agreed by purchasing.
        *crud("purchasing", "receivingtolerance"),
        *view("inventory", "gatevisit", "weighing"),
        # Polymer bought on circulars (L16): the contracts, the circulars as published, and the supplier's
        # rate-difference notes, drafted for the AP Manager to post.
        *crud("purchasing", "purchaseratecontract"),
        *crud("purchasing", "ratecontractline"),
        *crud("purchasing", "ratedifferencenote", actions=("add", "change", "view")),
        *view("purchasing", "ratedifferenceline"),
        *crud("sales", "priceindex", actions=("add", "view")),
        *crud("sales", "priceindexvalue", actions=("add", "view")),
    ],
    # -- the plant ------------------------------------------------------
    "Production Supervisor": [
        *REFERENCE,
        *HOW_IT_IS_MADE,
        *view("inventory", "stockmovement", "stockposition", "storagebin"),
        "inventory.view_stock_value",
        *view("hr", "employee"),
        *crud("manufacturing", "workorder", actions=("add", "change", "view")),
        *view("manufacturing", "bomchangeorder"),
        *crud("manufacturing", "qualityalert", actions=("add", "view")),
        *full("manufacturing", "workorderoperation", "workordercomponent",
              "workordersubstitute", "materialissue", "materialissueline",
              "productionentry", "productionscrap", "productionbyproduct", "timebooking",
              "downtime", "operationreport", "rebatch", "rebatchline", "bale", "baleline",
              "bagcount", "tapecount", "tapedoff", "tapeload", "fabricroll", "filmroll",
              "processroll", "rollmount", "loomwaste", "machineclock", "crewassignment",
              "meterreading", "spareissue", "toolusage"),
        *crud("manufacturing", "maintenancejob", actions=("add", "change", "view")),
        # A fault an operator reports at the station, raised here on their behalf or withdrawn when wrong (L11).
        *crud("manufacturing", "maintenancerequest", actions=("add", "change", "view")),
        # A photo check taken badly at the station is voided, saying why, and taken again (L11); one its station
        # cannot serve is taken in the office (O818).
        *crud("manufacturing", "photocheck", actions=("add", "change", "view")),
        # Readings are the scale's to post (the "Scale bridge" role), never a person's (O271):
        # a reading posted by hand is a typed weight without the PIN and the reason.
        *view("manufacturing", "scalereading"),
        # A counter's readings are its bridge's (L25); a reset or a wrong reading is the supervisor's to record.
        *crud("manufacturing", "counterreading", actions=("change", "view")),
        *crud("manufacturing", "taperunsetting", actions=("add", "view")),
        # The shift register is the supervisor's to mark.
        *crud("hr", "attendanceday", actions=("add", "change", "view")),
        *view("manufacturing", "loomstation", "stationattempt", "maintenanceschedule",
              "energymeter", "coatingcheck", "testcertificate", "complaint"),
        "manufacturing.weigh_at_station",
        # Told when a batch is held for the Quality Manager: the to-do opens the inspection.
        *view("quality", "inspection", "reading"),
        # Which lots carry the ISI mark, and which tests are due before the next one may (L29).
        *view("quality", "bislicence", "bistest", "isimarking"),
        # deliberately NOT the specifications, bills, routings or rates: the
        # floor makes what was specified, and a supervisor who could change
        # the bill could make any variance disappear. Nor costing.
    ],
    # The fitters' office: routine work, repairs, spares and the meters.
    "Maintenance": [
        *REFERENCE,
        *HOW_IT_IS_MADE,
        # Which scale is the weighbridge (g25 review F4): the instrument register's flag, nothing else of it.
        *view("quality", "instrument"),
        "quality.set_weighbridge",
        *view("inventory", "stockmovement", "stockposition", "storagebin", "stockadjustment"),
        "inventory.view_stock_value",
        *view("hr", "employee"),
        *full("manufacturing", "maintenanceschedule", "maintenancelabour", "spareissue",
              "energymeter", "machineposition"),
        # The equipment register (L11): who sold it, its serial, its warranty and its papers.
        *full("manufacturing", "equipment"),
        # Faults the floor reports (L11): taken up as a job, declined, or withdrawn when raised by mistake.
        *crud("manufacturing", "maintenancerequest", actions=("add", "change", "view")),
        *crud("manufacturing", "maintenancejob", actions=("add", "change", "view")),
        *crud("manufacturing", "meterreading", actions=("add", "change", "view")),
        *view("manufacturing", "energytariff", "downtime", "timebooking"),
        # deliberately NOT work orders or production entries: maintenance
        # keeps the machines, the floor records what they made.
    ],
    # The shared login on a station tablet. Operators say who they are
    # with their PIN; the login itself can do nothing else.
    "Station": [
        "manufacturing.weigh_at_station",
        "manufacturing.view_loomstation",
        # Not add_scalereading (O271): the tablet posting the reading it then weighs from is
        # a typed weight with no supervisor's PIN. The bridge posts, with its own key.
        *view("manufacturing", "scalereading"),
    ],
    # Whoever keeps how things are made: the recipes, the routes, the
    # machines and their rates, the reasons the floor chooses from. What a
    # recipe says is what a run is costed and planned against, so it is
    # not the planner's to change.
    "Process Engineer": [
        *REFERENCE,
        *full("manufacturing", "billofmaterials", "bomcomponent", "bombyproduct", "bomsubstitute",
              "routing", "routingoperation", "alternaterouting", "workcentre", "machine", "shift",
              "tool", "scrapreason", "downtimereason", "setupfamily", "changeoverrule"),
        # A recipe in use changes by a change order: a new version with a first day.
        *full("manufacturing", "bomchangeorder"),
        # What the machines' counters say each run made, beside what was weighed (L25).
        *view("manufacturing", "counterreading"),
        # The photos the floor takes for the checks the engineer's steps ask (L11).
        *view("manufacturing", "photocheck"),
        # The runs, to propose a recipe from what a closed one used (L27).
        *view("manufacturing", "workorder", "workordercomponent", "workorderoperation"),
        "manufacturing.apply_bomchangeorder",
        # What the customer's sack is made of and printed with: the
        # specifications write the recipes, so they are the engineer's.
        *full("manufacturing", "bagspecification", "fabricspecification", "tapespecification",
              "filmspecification", "linerspecification", "printdesign", "packingline", "machineposition"),
        *view("manufacturing", "bagcoatingline", "coretype", "toolusage", "workorder",
              "crewassignment", "taperunsetting"),
        # A cylinder back from the engraver starts its life again (O724); a void puts a mistake right.
        *crud("manufacturing", "toolrenewal", actions=("add", "change", "view")),
        # A new sack is a new item before it is a specification.
        *crud("inventory", "item", actions=("add", "change", "view")),
        *view("accounting", "tcssection"),
        *full("inventory", "itemunit"),
        *view("hr", "employee"),
    ],
    "Production Planner": [
        *REFERENCE,
        *HOW_IT_IS_MADE,
        *full("planning", "forecast", "masterscheduleentry", "planneddemand",
              "plannedorder", "planningaction", "planningrun", "transferroute", "shipmenthistory"),
        *crud("planning", "planningsettings", actions=("change", "view")),
        *crud("manufacturing", "workorder", actions=("add", "change", "view")),
        *crud("manufacturing", "workorderoperation", actions=("change", "view")),
        *full("manufacturing", "changeoverrule", "setupfamily", "alternaterouting"),
        *view("manufacturing", "bomchangeorder"),
        *crud("manufacturing", "tool", actions=("change", "view")),
        *crud("manufacturing", "toolrenewal", actions=("add", "change", "view")),
        # What each machine should make in a shift (O736): the plan's figure, set from a day, never edited.
        *crud("manufacturing", "productiontarget", actions=("add", "delete", "view")),
        *view("manufacturing", "crewassignment", "maintenancejob", "maintenanceschedule",
              "productionentry", "downtime", "maintenancerequest"),
        *view("inventory", "stockmovement", "stockposition", "stockreservation"),
        "inventory.view_stock_value",
        *view("sales", "salesorder", "salesorderline", "calloff", "quotation", "supplieditem"),
        *view("purchasing", "purchaseorder", "purchaseorderline", "vendorprice"),
        *crud("purchasing", "purchaserequisition", actions=("add", "view")),
        *crud("purchasing", "purchaserequisitionline", actions=("add", "view")),
        # deliberately NOT production entries or material issues: the plan
        # says what should happen, the floor records what did.
    ],
    "Quality Inspector": [
        *REFERENCE,
        *crud("sales", "returninspection", actions=("add", "view")),  # returns inspected (O721, w2-sal)
        *HOW_IT_IS_MADE,
        *crud("quality", "inspection", actions=("add", "change", "view")),
        *crud("quality", "reading", actions=("add", "change", "view")),
        *crud("quality", "calibration", actions=("add", "view")),
        # The supplier's certificate of analysis for a batch bought in (L28): recorded, posted, voided.
        *crud("quality", "suppliercertificate", actions=("add", "change", "view")),
        *full("quality", "suppliercertificateline"),
        # What the floor finds wrong is written down where the manager will see it.
        *crud("manufacturing", "qualityalert", actions=("add", "change", "view")),
        *crud("manufacturing", "correctiveaction", actions=("add", "change", "view")),
        *view("quality", "instrument", "characteristic", "inspectionplan", "planline"),
        # The ISI mark put on a tested lot is entered in the register (L29); a void is the manager's.
        *view("quality", "bislicence", "bistest"),
        *crud("quality", "isimarking", actions=("add", "view")),
        *crud("manufacturing", "coatingcheck", actions=("add", "view")),
        *crud("manufacturing", "testcertificate", actions=("add", "view")),
        *crud("purchasing", "receiptinspection", actions=("add", "change", "view")),
        *view("manufacturing", "workorder", "bagcount", "fabricroll", "processroll",
              "productionentry", "complaint", "correctiveaction", "taperunsetting"),
        *view("purchasing", "goodsreceipt", "goodsreceiptline"),
        *view("sales", "thirdpartyrelease", "delivery"),
        *view("inventory", "stockmovement"),
        # deliberately NOT the plans, the limits or the instruments: whoever
        # takes the reading does not also set the pass mark.
        # Who owns an action, who decided: picked from the employees.
        *view("hr", "employee"),
    ],
    "Quality Manager": [
        *REFERENCE,
        *view("hr", "employee"),
        *HOW_IT_IS_MADE,
        *full("quality", "inspection", "reading", "calibration", "instrument",
              "characteristic", "inspectionplan", "planline", "suppliercertificate",
              "suppliercertificateline"),
        # A failure under an advisory plan waits for them (RISKS.md, decision 22).
        "quality.decide_inspection",
        # The BIS licence, its scheme of testing and the marking register (L29).
        *full("quality", "bislicence", "bistest"),
        *crud("quality", "isimarking", actions=("add", "change", "view")),
        *crud("quality", "qualitysettings", actions=("change", "view")),
        *full("manufacturing", "complaint", "complaintlot", "correctiveaction", "qualityalert",
              "coatingcheck", "testcertificate"),
        *full("purchasing", "receiptinspection"),
        *full("sales", "thirdpartyrelease", "thirdpartyreleaseline"),
        *view("manufacturing", "workorder", "bagcount", "fabricroll", "processroll",
              "productionentry", "taperunsetting"),
        *view("purchasing", "goodsreceipt", "goodsreceiptline"),
        *view("sales", "delivery", "deliveryline", "salesorder"),
        *view("inventory", "stockmovement"),
        "inventory.view_stock_value",
    ],
    "GST Officer": [
        *REFERENCE,
        "gst.compile_returns",
        *crud("gst", "einvoice", actions=("add", "change", "view")),
        # Delete too: a bill prepared and never generated is the officer's to take back (the model
        # refuses a generated one), or a challan's void and a truck's move to another invoice wait
        # on a bill nobody in a role could remove (g38).
        *crud("gst", "ewaybill", actions=("add", "change", "view", "delete")),
        # Reverse charge: the self-invoice and the payment voucher are the officer's papers; the challan
        # moves money, so it is paid by the AP Manager, and read here.
        *crud("gst", "selfinvoice", actions=("add", "change", "view")),
        *view("gst", "paymentvoucher", "gstcashpayment"),
        *full("gst", "unitquantitycode"),
        # The figures and rates the officer works the returns and e-invoices at; the Controller confirms them (L14).
        *view("gst", "gstfigure", "gstrate"),
        # A party's GST registration is master data, not a booking: the
        # officer who files GSTR-1 by GSTIN is the one who finds it wrong.
        *crud("accounting", "partytaxprofile", actions=("add", "change", "view")),
        *view("accounting", "gstsettings", "journalentry", "journalline"),
        *full("accounting", "letterofundertaking"),
        *view("sales", "invoice", "invoiceline", "invoicelinetax", "delivery"),
        *view("purchasing", "bill", "billline", "billlinetax"),
        *view("manufacturing", "jobworkchallan", "jobworkline", "jobworkloss"),
        # deliberately NOT posting or editing an invoice or a bill: the
        # person who files the return reports what was booked, and does
        # not book it.
    ],
    "HR Admin": [
        *REFERENCE,
        # Logins and their roles: who may sign in, as what. Taking somebody
        # on or letting them go is the personnel office's; superusers stay
        # the admin's. A login is deactivated, never deleted.
        "auth.view_user", "auth.add_user", "auth.change_user", "auth.view_group",
        # Integrations are logins too, and their API keys credentials (apps/core/api_keys.py).
        *crud("core", "integration", actions=("add", "change", "view")),
        *crud("core", "apikey", actions=("add", "change", "view")), "core.view_apikeyuse",
        # Keeps the logins, so is who people ask when something failed.
        "core.view_servererror", "core.change_servererror",
        # The columns the office asked for, on any kind of record.
        *crud("core", "customfield"),
        # The factory licence and the boards' consents are the personnel office's to renew.
        *crud("core", "licence"),
        *full("hr", "attendanceday"),
        *crud("hr", "department"),
        *crud("hr", "employee"),
        *crud("hr", "leaverequest"),
        # The policies, each person's allowance and the year's end (O719): the personnel office's.
        *crud("hr", "leavepolicy"), *crud("hr", "leaveentitlement"),
        *crud("hr", "leaveyearclose", actions=("add", "view")), "hr.reopen_leaveyearclose",
        *view("hr", "leaveyearcloseline"),
        "hr.decide_leaverequest",
        "hr.view_every_leaverequest",
        # Anyone's leave, as HR, a manager's or not.
        "hr.decide_any_leaverequest",
        # The contract labour registers the inspector reads.
        *crud("hr", "labourcontractor", actions=("add", "change", "view")),
        *crud("hr", "contractworker", actions=("add", "change", "view")),
        # Expense claims, appraisals and recruitment are the personnel office's.
        *crud("hr", "expenseclaim"), *crud("hr", "expenseline"),
        "hr.decide_expenseclaim", "hr.decide_any_expenseclaim", "hr.view_every_expenseclaim",
        *crud("hr", "appraisal"), "hr.view_every_appraisal",
        *crud("hr", "jobopening"), *crud("hr", "applicant"),
        # Hours worked: anyone's recorded, decided and sent back, as HR.
        *crud("hr", "timesheet"), *crud("hr", "timesheetentry"),
        "hr.decide_timesheet", "hr.view_every_timesheet",
        # Comp-off earned by a day off worked or overtime taken as time off (L35), granted and voided.
        *crud("hr", "compoffgrant", actions=("add", "view")), "hr.void_compoffgrant",
        # A punch with only an in or an out, followed up until the day is entered (O734).
        *view("hr", "halfpunch"), "hr.dismiss_halfpunch",
        # Each person's papers and training, and the Factories Act's accident reports and register: the
        # personnel office keeps them, as it keeps the factory licence.
        *crud("hr", "employeedocument"), *crud("hr", "trainingrecord"), *crud("hr", "accident"),
        "hr.report_accident", "hr.void_accident",
    ],
    "Payroll Officer": [
        *view("hr", "expenseclaim", "expenseline"),
        "hr.view_every_expenseclaim",
        *REFERENCE,
        *full("hr", "attendanceday"),
        *view("hr", "department", "employee", "leaverequest", "leavepolicy", "payslip", "payslipline",
              "statutoryremittance"),
        *view("hr", "leaveentitlement", "leaveyearclose", "leaveyearcloseline"),
        # A rise dated back into paid months, and the arrears it owes month by month (O720).
        *crud("hr", "payrevision", actions=("add", "view")), "hr.withdraw_payrevision", *view("hr", "arrearsmonth"),
        # Unpaid leave is pay: payroll reads everyone's. So are approved hours.
        "hr.view_every_leaverequest",
        *view("hr", "timesheet", "timesheetentry"), "hr.view_every_timesheet",
        *full("hr", "paycomponent", "paycomponentslab", "employeecompensation"),
        *crud("hr", "payrun", actions=("add", "change", "view")),
        # The bank and the returns' master data, the law's dated figures, advances and the bank file.
        *full("hr", "employeepaydetails", "statutoryfigure", "minimumwage", "salarytaxschedule"),
        # Each person's tax year: the regime they chose, a previous employer's Form 12B, the old payroll's year
        # to date, the deductions the accountant verified (O716).
        *full("hr", "employeetaxyear"),
        # Confirms an account the Controller brought in, never one of their own entering (g101).
        "hr.confirm_employeepaydetails",
        # An advance's instalment, not the advance: giving one is picking the payment out, the ledger's side.
        *crud("hr", "salaryadvance", actions=("change", "view")),
        *crud("hr", "salarytransferfile", actions=("add", "view")), *view("hr", "salarytransfer"),
        # Reads the year's bonus declaration and puts its payout on a month's pay (their compensation rows);
        # declaring it posts, which is the Controller's.
        *view("hr", "bonusdeclaration", "bonusdeclarationline", "gratuitypayout"),
        # Works a leaver's settlement out and reads it (L34); posting it is the Controller's.
        *view("hr", "fullandfinalsettlement", "settlementrecovery"),
        # Comp-off (L35): overtime taken as time off is overtime not paid, so payroll grants and voids it too.
        *crud("hr", "compoffgrant", actions=("add", "view")), "hr.void_compoffgrant",
        # Keeps the register as HR does: a half punch is a day to enter (O734).
        *view("hr", "halfpunch"), "hr.dismiss_halfpunch",
        # deliberately NOT hr.post_payrun: whoever works the payroll out
        # does not also put it in the ledger and pay it.
    ],
    # Decides their own team's leave: the model refuses anyone they do
    # not manage, and the list shows only their reports'.
    "Line Manager": [
        *view("hr", "department", "employee", "leaverequest", "leavepolicy"),
        "hr.decide_leaverequest",
        # Their reports' claims to decide, their appraisals to write, the openings to read.
        *view("accounting", "account"),
        *view("hr", "expenseclaim", "expenseline"),
        "hr.decide_expenseclaim",
        # Their reports' hours to approve, reject or send back; never their own (the model refuses).
        *view("hr", "timesheet", "timesheetentry"),
        "hr.decide_timesheet",
        *crud("hr", "appraisal", actions=("add", "change", "view")),
        *view("hr", "jobopening", "applicant"),
        # An accident on their floor is theirs to write up first; HR reports it (Form 18).
        *crud("hr", "accident", actions=("add", "change", "view")),
    ],
    "Employee Self Service": [
        *crud("purchasing", "purchaserequisition", actions=("add", "change", "view")),
        *crud("purchasing", "purchaserequisitionline", actions=("add", "change", "view")),
        # deliberately NOT decide_purchaserequisition: nobody approves
        # their own request.
        *crud("hr", "leaverequest", actions=("add", "view")),
        *view("hr", "leavepolicy"),
        # One's own payslips (my-payslips/), and nobody else's.
        "hr.view_own_payslip",
        # deliberately NOT hr.decide_leaverequest
        # One's own expenses, and one's own appraisal to read and acknowledge.
        # The expense accounts, to say what a line was for.
        *view("accounting", "account"),
        *crud("hr", "expenseclaim", actions=("add", "change", "view")),
        *crud("hr", "expenseline"),
        # One's own hours, written while a draft and submitted to one's manager.
        *crud("hr", "timesheet"), *crud("hr", "timesheetentry"),
        *view("hr", "appraisal"),
        "hr.acknowledge_appraisal",
    ],
}

# Every role that reads parties sees every customer, but a rep, who sees
# their own (apps/sales/scoping.py). Given here rather than in each list
# so a role added later is not quietly limited to nobody's customers.
for _role, _permissions in ROLES.items():
    if _role != "Sales Rep" and "core.view_party" in _permissions:
        _permissions.append("sales.view_every_customer")


# A vendor's purchasing terms are the buyers' to keep; whether we buy from
# them at all is the approver's (and quality's), and whether their money is
# held is accounts'. The clerk who keeps the freight does not unblock them.
for _role, _extra in (
        ("Purchasing Clerk", ["purchasing.view_vendorprofile", "purchasing.add_vendorprofile",
                              "purchasing.change_vendorprofile"]),
        ("AP Manager", ["purchasing.view_vendorprofile", "purchasing.add_vendorprofile", "purchasing.change_vendorprofile",
                        "purchasing.set_vendor_standing", "purchasing.hold_vendor_payments"]),
        ("Controller", ["purchasing.view_vendorprofile", "purchasing.add_vendorprofile", "purchasing.change_vendorprofile",
                        "purchasing.delete_vendorprofile", "purchasing.set_vendor_standing",
                        "purchasing.hold_vendor_payments"]),
        ("Quality Manager", ["purchasing.view_vendorprofile", "purchasing.change_vendorprofile",
                             "purchasing.set_vendor_standing"])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# Imports and polymer on circulars (L21, L16): the Controller reads all three; the GST Officer reads the
# bills of entry the IMPG table is matched with, and records the returns filed.
ROLES["Controller"] = [*ROLES["Controller"], *view(
    "purchasing", "billofentry", "billofentryline", "customsvaluationdefault", "purchaseratecontract",
    "ratecontractline", "ratedifferencenote", "ratedifferenceline"), *view("accounting", "gstreturnfiled"),
    *view("sales", "priceindex", "priceindexvalue")]
ROLES["GST Officer"] = [*ROLES["GST Officer"], *view("purchasing", "billofentry", "billofentryline"),
                        *crud("accounting", "gstreturnfiled", actions=("add", "view"))]


# Files kept with a record are everyone's to read and add where they may
# read the record (apps/core/attachments.py); removing another person's
# is a manager's.
for _role in ROLES:
    ROLES[_role] = [*ROLES[_role], "core.view_attachment", "core.add_attachment"]
# Notes and follow-ups the same: written by whoever may read the record;
# changing or removing someone else's follow-up is a manager's.
for _role in ROLES:
    ROLES[_role] = [*ROLES[_role], "core.view_note", "core.add_note", "core.view_followup", "core.add_followup"]
for _role in ("Controller", "AR Manager", "AP Manager", "Stores Manager", "Quality Manager", "HR Admin",
              "Production Planner", "GST Officer"):
    ROLES[_role] = [*ROLES[_role], "core.delete_attachment", "core.change_followup", "core.delete_followup"]
# A role the HR Admin does not hold is only proposed, and given when someone
# who holds it confirms (apps/core/roles.py): every role reads the proposals
# for its own role and may confirm them. Which one, the proposal decides.
for _role in ROLES:
    ROLES[_role] = [*ROLES[_role], "core.view_roleproposal", "core.confirm_roleproposal"]

# A scale's bridge (deploy/scale_bridge): the Integration login its API key
# signs in as. It posts what the scale reads and nothing else, so it is
# added after the rights every person's role is given above (O271).
ROLES["Scale bridge"] = ["manufacturing.add_scalereading"]
# The machines' counter bridges (L25): loom picks and extruder kilogrammes, posted and nothing else.
ROLES["Counter bridge"] = ["manufacturing.add_counterreading"]

# The edit log (apps/core/history.py): every change to every record, old and new values, by whom and through
# what. The Controller reads it; so does the auditor, who reads the books and changes nothing. Added after the
# rights every role is given above, so the auditor is given no note, file or follow-up to add (read only).
ROLES["Controller"] = [*ROLES["Controller"], "core.view_recordevent"]

# A stock adjustment or count past the company's limit is approved by somebody other than the Stores Manager who
# wrote it (the review panel's supply chain seat, g105): the Controller reads both, lines and all, and approves.
ROLES["Controller"] = [*ROLES["Controller"], *view("inventory", "stockadjustment", "stockadjustmentline",
                                                   "stockcount", "stockcountline"),
                       "inventory.approve_stockadjustment"]
def _reads_everything():
    """Every right to read a kind of record, of every model: the auditor's (read only, nothing added or changed)."""
    from django.apps import apps

    rights = set()
    for model in apps.get_models():
        meta = model._meta
        if meta.app_label == "sessions":  # a session's key signs its login in: not a record to read
            continue
        if "view" in meta.default_permissions:
            rights.add(f"{meta.app_label}.view_{meta.model_name}")
        rights.update(f"{meta.app_label}.{codename}" for codename, _ in meta.permissions if codename.startswith("view_"))
    return sorted(rights)


ROLES["Auditor"] = ["core.view_recordevent", *_reads_everything()]
# The managing director, or the owner: every record read, nothing written, and with that the plant's figures
# (core.view_management, a right to read). Seeing pay, it signs in with a second factor (SECOND_FACTOR).
ROLES["Director"] = ["core.view_recordevent", *_reads_everything()]
# The roles that read every record and write none: a test that names who may read something names these with it.
READS_EVERY_RECORD = ("Auditor", "Director")
ROLES["Controller"] = [*ROLES["Controller"], "core.view_management"]
# Prepaid and deferred schedules (accounting.prepaid): the bookkeeper draws one, the controller starts and voids it
# (accounting.post_journalentry, which the bookkeeper does not hold).
ROLES["Controller"] = [*ROLES["Controller"], *crud("accounting", "prepaidschedule"),
                       *view("accounting", "prepaidrelease")]
ROLES["Bookkeeper"] = [*ROLES["Bookkeeper"], *crud("accounting", "prepaidschedule"),
                       *view("accounting", "prepaidrelease")]
# Bank reconciliation rules (accounting.bank_rules): kept by whoever keeps the statements; what one proposes is done
# only by a person who may do it by hand.
ROLES["Controller"] = [*ROLES["Controller"], *crud("accounting", "bankrule")]
ROLES["Bookkeeper"] = [*ROLES["Bookkeeper"], *crud("accounting", "bankrule")]

# A department's indent on stores and the issue that fills it (O735): the floor and maintenance raise indents,
# the department's head approves them, stores issue against them and take back what comes back, and the buyer
# passes what the shelf cannot cover to a requisition. Who took it, and for which department, is read off hr.
_INDENT = (*full("inventory", "indent", "indentline"), *view("hr", "department", "employee"))
_ISSUES = (*full("inventory", "storeissue", "storeissueline", "storereturn", "storereturnline"),
           *view("inventory", "indent", "indentline"), "inventory.change_indent",
           *view("hr", "department", "employee"))
ROLES["Production Supervisor"] = [*ROLES["Production Supervisor"], *_INDENT]
ROLES["Maintenance"] = [*ROLES["Maintenance"], *_INDENT]
ROLES["Line Manager"] = [*ROLES["Line Manager"], *_INDENT, "inventory.approve_indent"]
ROLES["Warehouse Staff"] = [*ROLES["Warehouse Staff"], *_ISSUES]
# The store's head passes the shortfall on: a draft requisition from the indent, for the buyer to take up.
ROLES["Stores Manager"] = [*ROLES["Stores Manager"], *_ISSUES,
                           *crud("purchasing", "purchaserequisition", actions=("add", "view")),
                           *view("purchasing", "purchaserequisitionline")]
ROLES["Purchasing Clerk"] = [*ROLES["Purchasing Clerk"], *view("inventory", "indent", "indentline")]
# An issue with no indent past the company's limit is approved by the Controller, who reads it, lines and all (g105).
ROLES["Controller"] = [*ROLES["Controller"], *view("inventory", "storeissue", "storeissueline")]
# O730: the store's head records what came back for repair damaged beyond use and writes it off there.
ROLES["Stores Manager"] = [*ROLES["Stores Manager"], "inventory.add_gatepassreturn"]
# O730: the guard names the shelf a returnable pass's goods leave and the bay damaged ones come back to.
ROLES["Security Guard"] = [*ROLES["Security Guard"], "inventory.view_warehouse"]
# Returnable packaging (depth): the store's head sets the kinds and their deposit and cancels a wrong movement;
# the store records pallets, cores and bags going out and coming back.
ROLES["Stores Manager"] = [*ROLES["Stores Manager"], *full("inventory", "packagingtype"),
                           *crud("inventory", "packagingmovement", actions=("add", "change", "view")),
                           *view("core", "party")]
ROLES["Warehouse Staff"] = [*ROLES["Warehouse Staff"], *view("inventory", "packagingtype"),
                            *crud("inventory", "packagingmovement", actions=("add", "view")), *view("core", "party")]
# ABC/XYZ classification (depth): the store's head runs and applies it; the store reads the classes (not the money,
# HidesStockMoney) and raises the cycle count they say is due.
ROLES["Stores Manager"] = [*ROLES["Stores Manager"],
                           *crud("inventory", "classificationrun", actions=("add", "change", "view")),
                           *view("inventory", "itemclassification")]
ROLES["Warehouse Staff"] = [*ROLES["Warehouse Staff"], *view("inventory", "classificationrun", "itemclassification")]
# Everyone's sign-ins, failed ones and sign-outs (apps/core/sign_ins.py): whoever keeps the logins. The auditor and
# the director read it as they read everything; each person reads their own without a right.
ROLES["HR Admin"] = [*ROLES["HR Admin"], "core.view_signinevent"]
# Vendor payments by bank file (accounting/bank_file.py): whoever pays writes the file, marks it sent (which posts its
# payments: accounting.post_payment) and returns a transfer the bank sends back. Not the Purchasing Clerk, who raises
# the bills.
ROLES["AP Manager"] = [*ROLES["AP Manager"], *crud("accounting", "vendortransferfile", actions=("add", "delete", "view")),
                       *view("accounting", "vendortransfer")]
ROLES["Controller"] = [*ROLES["Controller"], *crud("accounting", "vendortransferfile", actions=("add", "delete", "view")),
                       *view("accounting", "vendortransfer")]
# Balance confirmations (accounting/confirmations.py): whoever keeps the ledger writes to each party at a day, records
# the reply and clears the differences; the auditor and the director read them as they read everything.
_CONFIRMATIONS = [*crud("accounting", "balanceconfirmationrun"),
                  *crud("accounting", "balanceconfirmation", actions=("add", "change", "delete", "view")),
                  "accounting.reply_balanceconfirmation", *crud("accounting", "replyitem"),
                  "accounting.clear_replyitem"]
ROLES["Bookkeeper"] = [*ROLES["Bookkeeper"], *_CONFIRMATIONS]
ROLES["Controller"] = [*ROLES["Controller"], *_CONFIRMATIONS]

# WhatsApp (apps/core/whatsapp.py, w3-portal): the Controller keeps the templates as approved and the rules that send
# them; the Sales Manager and the AR Manager record who agreed and their withdrawal, read the messages and send a
# failed one again, once. Everyone else reads none of it.
_WHATSAPP_PEOPLE = [*crud("core", "whatsappoptin", actions=("add", "view")), "core.withdraw_whatsappoptin",
                    "core.view_whatsappmessage", "core.resend_whatsappmessage", "core.view_whatsapptemplate"]
ROLES["Controller"] = [*ROLES["Controller"], *full("core", "whatsapptemplate"), "core.view_whatsappmessage"]
ROLES["Sales Manager"] = [*ROLES["Sales Manager"], *_WHATSAPP_PEOPLE]
ROLES["AR Manager"] = [*ROLES["AR Manager"], *_WHATSAPP_PEOPLE]


# Who signs in with a second factor (apps/core/second_factor.py): whoever
# holds any of these, by any role or on their own, and every superuser. The
# Controller posts payments, the Payroll Officer sees pay, the HR Admin
# keeps logins; anyone else given one of these rights needs it too.
# Every right that pays money or changes where it goes (review F3), with
# the ones that see pay and keep logins. core 0002_squashed_2026_special
# puts this list on file (its GUARDED); a right added here needs a
# migration seeding it too (EveryGuardedRightIsSeededTests).
SECOND_FACTOR = [
    "accounting.post_payment",  # posts a payment
    "hr.pay_expenseclaim",  # pays an approved expense claim
    "core.add_partybankaccount",  # where a party's money goes
    "core.change_partybankaccount",
    "core.confirm_partybankaccount",  # says money may go to an account (g98)
    "purchasing.approve_purchaseorder",  # signs for what is spent (g98)
    "hr.add_employeepaydetails",  # where a person's pay goes
    "hr.change_employeepaydetails",
    "hr.confirm_employeepaydetails",  # says a person's pay may go to an account (g101)
    "hr.add_salarytransferfile",  # the bank file that pays the run
    "hr.add_salaryadvance",  # pays an advance out
    "purchasing.hold_vendor_payments",  # holds or releases a vendor's payments
    "hr.view_payslip",  # sees pay
    "hr.view_employeepaydetails",  # sees pay and bank details
    "auth.change_user",  # keeps logins
    "auth.add_user",
    "inventory.approve_stockadjustment",  # signs for stock written off past the limit (g105)
]


class Command(BaseCommand):
    help = "Create or update the default role groups and their permissions."

    @transaction.atomic
    def handle(self, *args, **options):
        verbosity = options["verbosity"]
        missing = []
        for role_name, permission_names in ROLES.items():
            group, created = Group.objects.get_or_create(name=role_name)
            permissions = []
            for name in permission_names:
                app_label, codename = name.split(".", 1)
                try:
                    permissions.append(
                        Permission.objects.get(
                            content_type__app_label=app_label, codename=codename
                        )
                    )
                except Permission.DoesNotExist:
                    missing.append(f"{role_name}: {name}")
            group.permissions.set(permissions)
            if verbosity:
                verb = "created" if created else "updated"
                self.stdout.write(f"{verb} {role_name} ({len(permissions)} permissions)")
        from apps.core.second_factor import GuardedRight

        guarded = []
        for name in SECOND_FACTOR:
            app_label, codename = name.split(".", 1)
            permission = Permission.objects.filter(content_type__app_label=app_label, codename=codename).first()
            if permission is None:
                missing.append(f"second factor: {name}")
            else:
                guarded.append(GuardedRight.objects.get_or_create(permission=permission)[0].pk)
        GuardedRight.objects.exclude(pk__in=guarded).delete()
        if missing:
            # A misspelt permission used to be printed and passed over, and
            # the role went out a right short. Nothing is saved instead.
            raise CommandError("No such permission, so no roles were changed:\n  "
                               + "\n  ".join(missing))

# The GST credit ledger's own entries (apps/gst): credit reversed and reclaimed, the monthly set-off and the
# cash ledger's deposits. The officer books what the return claims and sets off; money from the bank is the
# AP Manager's, as the reverse-charge challan is; the accounts they post to are the Controller's.
for _role, _extra in (
        ("GST Officer", [*crud("gst", "creditreversal", actions=("add", "view")), "gst.view_gstledgers",
                         *crud("gst", "blockedcredit"), "gst.view_gstsetoff"]),
        ("AP Manager", ["gst.view_creditreversal", "gst.view_blockedcredit",
                        *crud("gst", "gstsetoff", actions=("add", "view"))]),
        ("Controller", [*crud("gst", "gstledgers", actions=("add", "change", "view")), "gst.view_creditreversal",
                        "gst.view_gstsetoff", "gst.view_blockedcredit"])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# w2-sal, part 2: freight terms, broker commission, tenders, samples and artwork, CRM basics. The sales settings
# (which charge is freight, where samples and brokerage land) are the Controller's to keep and the sales side's
# to read.
# A broker's scheme is the sales manager's; the rep picks it on an order. What is accrued is read by sales and
# accounts; a broker is billed and the bill voided by accounts payable (a broker is paid as a vendor).
for _role, _extra in (
        ("Controller", [*crud("sales", "salessettings", actions=("change", "view")), *view("sales", "brokerscheme"),
                        *view("sales", "brokercommission"),
                        *crud("sales", "brokerbill", actions=("add", "change", "view"))]),
        ("Sales Manager", [*view("sales", "salessettings"), *crud("sales", "brokerscheme"),
                           *view("sales", "brokercommission"), *view("sales", "brokerbill")]),
        ("Sales Rep", [*view("sales", "brokerscheme")]),
        ("AR Manager", [*view("sales", "salessettings"), *view("sales", "brokercommission")]),
        ("AP Manager", [*view("sales", "brokercommission"),
                        *crud("sales", "brokerbill", actions=("add", "change", "view"))])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# Tenders: prepared, ranked and decided by the sales side; the deposit is moved by accounts (sales.move_emd).
for _role, _extra in (
        ("Sales Rep", [*crud("sales", "tender", actions=("add", "change", "view")), *full("sales", "tenderline"),
                       *full("sales", "tenderbid"), *view("sales", "emdmovement")]),
        ("Sales Manager", [*full("sales", "tender", "tenderline", "tenderbid"), *view("sales", "emdmovement")]),
        ("AR Manager", [*view("sales", "tender", "tenderline", "tenderbid", "emdmovement"), "sales.move_emd"]),
        ("Controller", [*view("sales", "tender", "tenderline", "tenderbid", "emdmovement"), "sales.move_emd"])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# Artwork: drawn and sent by the sales side, which records the customer's answer (sales.decide_artworkversion);
# read by whoever plans and releases the printed bag. Samples ship as orders; their account is the controller's.
for _role, _extra in (
        ("Sales Rep", [*crud("sales", "artwork", actions=("add", "change", "view")), *full("sales", "artworkversion"),
                       "sales.decide_artworkversion"]),
        ("Sales Manager", [*full("sales", "artwork", "artworkversion"), "sales.decide_artworkversion"]),
        ("Production Planner", [*view("sales", "artwork", "artworkversion")]),
        ("Production Supervisor", [*view("sales", "artwork", "artworkversion")]),
        ("Quality Manager", [*view("sales", "artwork", "artworkversion")]),
        # O822: the engineer names the customer's artwork on a print design, whose approval is read off it.
        ("Process Engineer", [*view("sales", "artwork", "artworkversion")])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# L13: templates and activity plans are the sales manager's to keep and every rep's to use; a rep writes a draft
# quotation's headings and notes, merges their own leads twice entered and undoes the merge.
for _role, _extra in (
        ("Sales Rep", [*view("sales", "quotationtemplate", "quotationtemplateline", "activityplan", "activityplanstep"),
                       *full("sales", "quotationtext"), *crud("sales", "leadmerge", actions=("add", "change", "view"))]),
        ("Sales Manager", [*full("sales", "quotationtemplate", "quotationtemplateline", "quotationtext", "activityplan",
                                 "activityplanstep"), *crud("sales", "leadmerge", actions=("add", "change", "view"))])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# L20 export papers (sales.exports): accounts receivable type each export's shipping bill, record what the bank
# realised with its eBRC (applying the receipt, which books the exchange difference) and move IGST still on a buyer
# to the refund; they book the refund customs pay. The refund claim is the GST officer's to make, lodge and void.
# The FEMA period is the controller's to keep, as dated data. The sales side reads the papers.
for _role, _extra in (
        ("AR Manager", [*full("sales", "shippingbill", "exportrealisation"), "sales.add_exportigst",
                        "sales.view_exportigst", *view("sales", "realisationperiod", "igstrefundclaim",
                                                       "igstrefundclaimline"),
                        *crud("sales", "igstrefundreceipt", actions=("add", "change", "view"))]),
        ("GST Officer", [*view("sales", "shippingbill", "exportrealisation", "realisationperiod", "exportigst",
                               "igstrefundreceipt"),
                         *full("sales", "igstrefundclaim", "igstrefundclaimline"), "sales.lodge_igstrefundclaim"]),
        ("Controller", [*view("sales", "shippingbill", "exportrealisation", "exportigst", "igstrefundclaim",
                              "igstrefundclaimline"), "sales.add_exportigst",
                        *crud("sales", "realisationperiod", actions=("add", "change", "view")),
                        *crud("sales", "igstrefundreceipt", actions=("add", "change", "view"))]),
        ("Sales Manager", [*view("sales", "shippingbill", "exportrealisation", "realisationperiod")])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# L37 export incentives (sales.incentives) and licences (purchasing.licences). Accounts receivable book RoDTEP and
# drawback on each shipping bill, credit the scrips customs issue, book drawback received, write off what customs
# never credit, and sell a scrip or let it lapse. Accounts payable keep the Advance Authorisation and EPCG licences,
# the bills of entry under them and the exports that discharge them, redeem a licence by its EODC, and pay basic
# customs duty from a scrip. The controller keeps the rates and the obligation rules as dated data; the rest read.
for _role, _extra in (
        ("AR Manager", [*view("sales", "incentiverate"), *crud("sales", "exportincentive", actions=("add", "change",
                                                                                                    "view")),
                        *crud("sales", "incentiveclearing", actions=("add", "change", "view")),
                        *full("sales", "incentivescrip", "scripline"), "sales.credit_incentivescrip",
                        *crud("sales", "scripuse", actions=("add", "change", "view"))]),
        ("AP Manager", [*full("purchasing", "licence", "licenceexport"), "purchasing.redeem_licence",
                        *view("purchasing", "obligationrule"),
                        *crud("purchasing", "billscrippayment", actions=("add", "change", "view")),
                        *view("sales", "shippingbill", "incentivescrip", "scripuse")]),
        ("Controller", [*full("sales", "incentiverate"), *full("purchasing", "obligationrule"),
                        *view("sales", "exportincentive", "incentiveclearing", "incentivescrip", "scripline",
                              "scripuse"),
                        *view("purchasing", "licence", "licenceexport", "billscrippayment")]),
        ("GST Officer", [*view("sales", "incentiverate", "exportincentive", "incentiveclearing", "incentivescrip",
                               "scripline", "scripuse")]),
        ("Purchase Manager", [*view("purchasing", "licence", "licenceexport", "obligationrule")]),
        ("Sales Manager", [*view("sales", "exportincentive")])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# w3-gst part 2: interest and fees on TDS deducted, deposited or filed late (s.201(1A), s.234E), booked and paid over by
# whoever pays TDS over, who also records each quarter's statement as filed; the due dates and the TDS figures are
# kept and confirmed by the Controller, as every dated rate is, and read by the officers who work from them.
for _role, _extra in (
        ("AP Manager", [*crud("purchasing", "tdscharge", actions=("add", "view")),
                        *crud("accounting", "tdsstatement", actions=("add", "view")),
                        *view("accounting", "duedaterule", "tdsfigure")]),
        ("Controller", [*view("purchasing", "tdscharge"), *view("accounting", "tdsstatement"),
                        *crud("accounting", "duedaterule"), "accounting.confirm_duedaterule",
                        *crud("accounting", "tdsfigure"), "accounting.confirm_tdsfigure"]),
        ("GST Officer", [*view("accounting", "duedaterule")])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# w3-gst part 2: the annual returns as filed are the GST Officer's to record, as the monthly ones are; the Controller
# reads them. The statutory calendar is read by whoever reads the due dates: the payroll officer too, for PF and ESI.
for _role, _extra in (
        ("GST Officer", [*crud("gst", "annualreturnfiled", actions=("add", "view"))]),
        ("Controller", [*view("gst", "annualreturnfiled")]),
        ("Payroll Officer", [*view("accounting", "duedaterule")])):
    ROLES[_role] = [*ROLES[_role], *_extra]

# w3-gst part 3: Form 26AS is kept and matched, and a match undone, by the Controller, who confirms what customers
# deducted (sales.change_customertds); the AR Manager, who records the deductions and chases the customers, reads the
# reconciliation and keeps the TAN register (which customer a deductor's TAN is).
for _role, _extra in (
        ("Controller", [*crud("gst", "form26as", actions=("add", "view", "delete")),
                        *crud("gst", "form26asmatch", actions=("add", "change", "view")), *crud("gst", "deductortan")]),
        ("AR Manager", [*view("gst", "form26as", "form26asmatch"),
                        *crud("gst", "deductortan", actions=("add", "change", "view"))])):
    ROLES[_role] = [*ROLES[_role], *_extra]
