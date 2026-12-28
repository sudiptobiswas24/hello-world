"""
Writes classification.json for survey_ops.py from the decisions below, reading each operation's class and each
file's sha256 from the tree (run from the worktree root, PYTHONPATH=.). Decisions are keyed app/migration#op.
Re-run after reading a changed or new migration; survey_ops.py then says whether every special operation is covered.
"""

import hashlib
import json
import os
import pathlib
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django  # noqa: E402

django.setup()
from django.db.migrations.loader import MigrationLoader  # noqa: E402

S, D, R, X = "CARRY-SCHEMA", "CARRY-SEED", "DROP-ROWFIX", "REGENERATED"
FRESH = "Fresh DB: no such rows at migrate time."

T = {  # trigram pairs, as in the four *_list_indexes migrations
    "accounting": [("accounting_payment", "number"), ("accounting_payment", "reference"), ("accounting_payment", "memo"),
                   ("accounting_journalentry", "reference"), ("accounting_journalentry", "memo")],
    "inventory": [("inventory_stockmovement", "reference"), ("inventory_lot", "code"),
                  ("inventory_lot", "supplier_reference")],
    "purchasing": [("purchasing_purchaseorder", "number"), ("purchasing_purchaseorder", "reference"),
                   ("purchasing_bill", "number"), ("purchasing_bill", "reference"),
                   ("purchasing_goodsreceipt", "number"), ("purchasing_goodsreceipt", "reference")],
    "sales": [("sales_invoice", "number"), ("sales_invoice", "reference"), ("sales_salesorder", "number"),
              ("sales_salesorder", "reference"), ("sales_delivery", "number"), ("sales_delivery", "reference"),
              ("sales_quotation", "number"), ("sales_quotation", "reference")],
}


def trigram(app):
    pairs = ", ".join(f"({t!r}, {c!r})" for t, c in T[app])
    tables = sorted({t for t, _c in T[app]})
    return (S, f"pg_trgm and {len(T[app])} GIN trigram indexes on UPPER(col::text) (apps/core/trigram.py:25-57), "
               "made by RunPython only: no model Meta declares them, so makemigrations cannot regenerate them; "
               "?search= reads them (apps/core/api.py:646).",
            f"C1 trigram_indexes({pairs}); needs {', '.join(tables)}; SQLite: returns at once (trigram.py:29-30).")


def regen(what):
    return (X, f"State reference to project code ({what}); not a database object. The autodetector writes it again "
               "from the models (state diff old history vs models: no changes).", "nothing: makemigrations")


DECISIONS = {
    "accounting/0016_list_indexes#2": trigram("accounting"),
    "accounting/0023_account_holds_money#1": (R, "Marks holds_money on accounts existing payments, statements and the "
        "company's bank named (_holds_money.mark). " + FRESH + " setup_indian_books makes each account with "
        "holds_money set (setup_indian_books.py:278-298).", ""),
    "accounting/0030_tds_rates_by_date#0": regen("TdsRate bases=(apps.accounting.dated_rates.DatedRate, Model)"),
    "accounting/0030_tds_rates_by_date#7": (R, "One unconfirmed TdsRate per existing TdsSection, from the section's "
        "old columns before they go. No migration makes a TdsSection; on a fresh DB sections and dated rates come "
        "together from statutory_load (statutory_load.py:107-121), via setup_indian_books / setup_statutory.", ""),
    "accounting/0033_reverse_charge_waiting_account_cutover#0": (R, "Sets reverse_charge_waiting_account to 1319 on "
        "existing reverse-charge taxes. setup_indian_books does the same for new books "
        "(setup_indian_books.py:189-190).", ""),
    "accounting/0035_tcs_declaration_form_follows_its_date#1": (R, "Re-names TcsDeclaration.form by date on existing "
        "rows. save() sets it on every new row (accounting/tcs.py:149).", ""),
    "accounting/0039_bank_rate#0": regen("BankRate bases DatedRate; table only, it seeds nothing: rows are entered "
                                         "by the accountant, accounting/bank_rate.py:1-11"),
    "assets/0007_what_each_asset_stands_on#3": (R, "Freezes asset account, accumulated account and method on existing "
        "fixed assets from their posted entries. " + FRESH, ""),
    "assets/0008_tax_depreciation_by_block#4": regen("bases DatedRate; table only: blocks and rates come from "
                                                     "load_tax_depreciation_rates.py:37-46"),
    "core/0017_sequence_counter_per_year#1": (R, "Copies each existing yearly DocumentSequence counter into "
        "DocumentSequenceYear before current_year goes. " + FRESH, ""),
    "core/0023_attachments#0": regen("upload_to=apps.core.attachments._path"),
    "core/0033_kept_credentials_digested#1": (R, "Digests existing kept passwords; one KeptCredential per existing "
        "User. No migration makes a User. " + FRESH, ""),
    "core/0034_kept_credentials_at_the_event#3": (R, "Re-keeps existing KeptCredential rows at the event, from "
        "RecordEvent history. " + FRESH, ""),
    "core/0038_guarded_rights_seeded#0": (D, "13 GuardedRight rows (Permission and ContentType made if missing) on "
        "file from the first migrate, before setup_roles: a database migrated and not yet set up signed a guarded "
        "right in on a password alone (review F3, F10). Nothing else makes them until setup_roles runs.",
        "C3, merged with core 0055: module-level GUARDED (17 tuples) + seed()/unseed() verbatim; the name GUARDED "
        "is read by tests_second_factor.py:88-99,144-151."),
    "core/0041_secondfactor_sealed_secret#1": (R, "Seals existing SecondFactor.secret into sealed_secret before the "
        "clear column goes. " + FRESH, ""),
    "core/0042_documentnumbering#1": (D, "The DocumentNumbering row pk=1 (O257). post_migrate make_the_numbering_row "
        "also makes it (core/apps.py:15-29,274), so a full migrate is covered either way; carried for a partial "
        "migrate, at no cost.", "C4 apps.get_model('core','DocumentNumbering').objects.get_or_create(pk=1); "
        "reverse noop; needs core.DocumentNumbering."),
    "core/0043_edit_log#0": (X, "LedgerChange, managed=False, db_table core_ledgerchange (the default name), "
        "decoder=ledger_log._Exact: state only, makes no table. Regenerated from the model. The table itself is "
        "ledger_log.create()'s (C2).", "nothing: makemigrations"),
    "core/0055_guarded_rights_added#0": (D, "4 more GuardedRight rows (confirm_partybankaccount, "
        "approve_purchaseorder, confirm_employeepaydetails, approve_stockadjustment): 0038+0055 = setup_roles."
        "SECOND_FACTOR's 17.", "C3 (merged with core 0038)."),
    "gst/0012_kept_as_issued#4": (R, "Fills recipient_gstin and letterhead on existing self-invoices and payment "
        "vouchers from today's settings. " + FRESH, ""),
    "hr/0009_statutory_contributions#12": (R, "posted_liability_account on lines of posted pay runs. " + FRESH, ""),
    "hr/0019_claims_paid_from_hold_money#0": (R, "Marks holds_money on accounts existing claims were paid from "
        "(_holds_money.mark). " + FRESH, ""),
    "hr/0021_a_claim_keeps_every_entry_it_posted#1": (R, "Links existing claims to the entries they name. " + FRESH, ""),
    "hr/0034_esi_reads_the_dated_rates#0": (R, "Clears ESI components' ceilings; existing ESI compensation rows "
        "become 1. " + FRESH, ""),
    "hr/0043_punched_days_a_hand_corrected#0": (R, "Re-marks hand-corrected punched days as manual. " + FRESH, ""),
    "hr/0045_seal_a_persons_particulars#0": regen("apps.core.sealed.SealedCharField; column type TextField from "
                                                  "get_internal_type, sealed.py:93-94"),
    "hr/0045_seal_a_persons_particulars#1": regen("apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#2": regen("apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#3": regen("apps.core.sealed.SealedDateField"),
    "hr/0045_seal_a_persons_particulars#4": regen("apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#5": regen("apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#6": (R, "Seals plaintext in 6 columns and scrubs them from "
        "core_recordevent.changes, by raw SQL (cursor; ::jsonb cast on PostgreSQL, hr 0045:41). Fresh DB: no "
        "plaintext, the field seals every value it saves (sealed.py:104-108).", ""),
    "inventory/0009_stockmovement_document_quantity_stockmovement_uom_and_more#2": (R, "uom and document_quantity on "
        "existing movements. " + FRESH, ""),
    "inventory/0030_refold_company_wide_valuation#0": (R, "Deletes company-wide valuation snapshots, a cache the next "
        "read refolds. " + FRESH, ""),
    "inventory/0033_list_indexes#3": trigram("inventory"),
    "inventory/0037_refold_below_zero_fifo_and_specific#0": (R, "Deletes FIFO and specific snapshots (cache). "
        + FRESH, ""),
    "inventory/0039_moved_from#1": (R, "moved_from on existing arrivals. " + FRESH, ""),
    "inventory/0040_movement_money#1": (R, "Gives each existing movement its money by replay, deletes every snapshot, "
        "prints what it could not read. " + FRESH, ""),
    "inventory/0047_reason_follows_books_opening#1": (R, "The existing OPENING reason follows the books' opening "
        "account. setup_stores makes it with follows_books_opening (setup_stores.py:80).", ""),
    "inventory/0052_movement_booked_on#1": (R, "booked_on from occurred_at on existing movements; new rows set it. "
        + FRESH, ""),
    "inventory/0063_stockmovement_gives_back#1": (R, "gives_back on existing return-to-stores movements. " + FRESH, ""),
    "manufacturing/0001_initial#3": regen("bases apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0001_initial#4": regen("bases apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0001_initial#5": regen("bases apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0032_fold_thread_colours_solvents#14": (R, "Folds print colours on existing bag specifications. "
        + FRESH, ""),
    "manufacturing/0033_coating_blend#1": (R, "One coating line per existing specification with a lamination item. "
        + FRESH, ""),
    "manufacturing/0059_liner_line#1": regen("bases apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0059_liner_line#2": regen("bases apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0078_workorder_wip_account#1": (R, "Freezes wip_account on existing released and closed runs. "
        + FRESH, ""),
    "manufacturing/0086_scale_readings_are_the_bridges#0": (R, "Moves add_scalereading from existing Station and "
        "Production Supervisor groups to Scale bridge. On a fresh DB it only makes the Scale bridge group (and the "
        "permission, named as create_permissions names it): setup_roles makes that group with that right "
        "(setup_roles.py:965) at every start (deploy/entrypoint.sh:21), as it makes every other role; every test "
        "using the role calls setup_roles.", ""),
    "manufacturing/0088_scale_reading_names_its_weighing#3": (R, "Repairs a never-released draft (g25 test and dev "
        "databases): carries inventory_weighing.gross/tare_reading_id across and drops them (raw ALTER on "
        "PostgreSQL, _remake_table on SQLite). Those columns never exist on a database built from the released "
        "history: elsewhere it introspects and returns.", ""),
    "manufacturing/0089_shift_code_unique_whatever_the_case#0": (R, "Pre-check: refuses, changing nothing, when two "
        "shifts share a code in other letters. " + FRESH + " The Lower(code) UniqueConstraint is in Meta and "
        "regenerated.", ""),
    "manufacturing/0090_work_centre_rate_positive#0": (R, "Pre-check: refuses when a work centre is rated at nought "
        "or less. " + FRESH + " The constraint is in Meta.", ""),
    "manufacturing/0099_photo_checks#4": regen("upload_to=apps.manufacturing.photo_checks._path"),
    "purchasing/0044_list_indexes#3": trigram("purchasing"),
    "purchasing/0058_challans_paid_from_hold_money#0": (R, "Marks holds_money on accounts existing TDS challans were "
        "paid from (_holds_money.mark). " + FRESH, ""),
    "purchasing/0060_allocation_dated_on_its_own_day#1": (R, "BillPayment.date from its payment's day. " + FRESH, ""),
    "purchasing/0061_bill_keeps_its_msme_category#1": (R, "msme_category on posted bills from the vendor's profile. "
        + FRESH, ""),
    "purchasing/0063_a_supplier_credit_note_is_one_in_its_year#3": (R, "supplier_note_key on existing debit notes; "
        "clashes printed, not merged. " + FRESH, ""),
    "purchasing/0074_posted_account#1": (R, "posted_account on existing TDS deductions from their entries; refuses "
        "where an entry does not say. " + FRESH, ""),
    "purchasing/0076_a_vendor_invoice_is_one_in_its_year#2": (R, "reference_key on existing bills. " + FRESH, ""),
    "purchasing/0079_document_numbers_keyed_by_one_rule#0": (R, "Re-keys reference_key and supplier_note_key on every "
        "existing bill. " + FRESH, ""),
    "purchasing/0081_approved_figures_in_base#0": (R, "approved_figures put in the base currency on existing "
        "approved orders. " + FRESH, ""),
    "purchasing/0082_billlinetax_owed_account#1": (R, "owed_account on existing reverse-charge bill line taxes. "
        + FRESH, ""),
    "purchasing/0083_billlinetax_credit_accounts#3": (R, "waiting and credit accounts on existing reverse-charge bill "
        "line taxes. " + FRESH, ""),
    "purchasing/0087_customs_valuation_defaults#0": (D, "The one CustomsValuationDefault row (Customs Valuation "
        "Rules 2007 r.10(2) provisos: freight 20%, insurance 1.125% of FOB, from 26 Sep 2017, unconfirmed). Nothing "
        "else makes it; CustomsValuationDefault.on() refuses without a row (purchasing/imports.py:71-78).",
        "C5 get_or_create(valid_from=date(2017, 9, 26), defaults={'freight_percent': Decimal('20'), "
        "'insurance_percent': Decimal('1.125'), 'citation': CITATION, 'confirmed': False}); reverse unload()."),
    "purchasing/0089_taxes_taken_under#3": (R, "taxes_taken_under on existing bills and orders. " + FRESH, ""),
    "purchasing/0090_bill_keeps_its_terms_due_date#1": (R, "terms_due_date from due_date on existing bills; MSME bills "
        "left to post_migrate keep_unkept_due_dates. " + FRESH, ""),
    "purchasing/0093_a_discount_a_row#1": (R, "One BillDiscount per existing bill's settlement discount. " + FRESH, ""),
    "purchasing/0095_what_a_note_undid_of_each_discount#2": (R, "undone_amount on existing discounts. " + FRESH, ""),
    "purchasing/0098_deduction_at_a_nil_rate#3": (R, "reversed_on from the reversal entry's day on existing "
        "deductions. " + FRESH, ""),
    "purchasing/0098_deduction_at_a_nil_rate#5": (R, "Forward is noop; backward refuses while nil-rate rows exist. "
        "A fresh history has no backward across it.", ""),
    "sales/0032_return_allocations#0": (R, "DeliveryAllocation rows for existing posted returns. " + FRESH, ""),
    "sales/0037_order_line_tolerance#7": (R, "Tolerance 0 on existing order lines. " + FRESH, ""),
    "sales/0043_list_indexes#4": trigram("sales"),
    "sales/0046_customer_sales_rep#2": (R, "view_every_customer to existing groups and users that read parties. On a "
        "fresh DB view_party does not exist yet during migrate, so it returns having made only the permission row "
        "create_permissions makes anyway, with the same name; setup_roles gives it.", ""),
    "sales/0063_allocation_dated_on_its_own_day#1": (R, "InvoicePayment.date from its payment's day. " + FRESH, ""),
    "sales/0065_seed_approved_figures#0": (R, "Despite the name: approved_figures on existing approved orders. "
        + FRESH, ""),
    "sales/0067_seed_charge_lines_by_name#0": (R, "Despite the name: raises charge lines' figures on orders 0065 "
        "seeded (reads django_migrations for when 0065 ran). " + FRESH, ""),
    "sales/0071_posted_account#1": (R, "posted_account on existing TCS collections; refuses where an entry does not "
        "say. " + FRESH, ""),
    "sales/0072_tcs_section_by_date#1": (R, "section_code on existing TCS collections. " + FRESH, ""),
    "sales/0075_tcs_codes_kept#2": (R, "collection_code and section_code on existing collections and challans. "
        + FRESH, ""),
    "sales/0077_one_opportunity_an_order#0": (R, "Pre-check: refuses when two opportunities were won into one order. "
        + FRESH + " The constraint is in Meta.", ""),
    "sales/0079_b2cl_limit_filled#0": (R, "b2cl_limit on posted invoices from the setting; prints the count. "
        + FRESH, ""),
    "sales/0080_approved_figures_in_base#0": (R, "approved_figures put in the base currency on existing approved "
        "sales orders. " + FRESH, ""),
    "sales/0084_taxes_taken_under#4": (R, "taxes_taken_under on existing documents. " + FRESH, ""),
    "sales/0086_a_discount_a_row#1": (R, "One InvoiceDiscount per existing invoice's settlement discount. "
        + FRESH, ""),
    "sales/0088_what_a_note_undid_of_each_discount#2": (R, "undone_amount on existing discounts. " + FRESH, ""),
    "sales/0088_what_a_note_undid_of_each_discount#4": (R, "undone_amount on existing write-offs. " + FRESH, ""),
    "sales/0103_returns_made_before_replacements_count_as_credited#0": (R, "credited=True on existing posted returns. "
        + FRESH, ""),
    "web/0001_books_change_log#0": (S, "The books' change log (ledger_log.py:88-173): core_ledgerchange with its "
        "bigserial and 2 indexes, functions erp_ledger_change() and erp_ledger_change_kept(), guard triggers on the "
        "log (UPDATE/DELETE, TRUNCATE) and core_recordevent, REVOKE TRUNCATE, the erp_ledger_change trigger on the "
        "19 books tables. Not in any model (LedgerChange is managed=False).",
        "C2: one op for web 0001-0003, calling the live ledger_log.create() and grant_app(); reverse drops the "
        "triggers then drop(). Needs every product table and core_recordevent. SQLite: returns at once."),
    "web/0002_books_log_two_roles#0": (S, "The trigger function made again SECURITY DEFINER (the same create()) and "
        "grant_app(): the application's role made if absent, rows to read and write, default privileges, the log "
        "read only (ledger_log.py:193-236).", "C2."),
    "web/0003_every_table_logged#0": (S, "The trigger on every product table: create() with no list reads "
        "product_tables() by introspection (ledger_log.py:147-152,168-173).", "C2."),
}

HELPERS = {
    "apps/accounting/migrations/_holds_money.py": "mark(): used only by accounting 0023, hr 0019 and purchasing 0058, "
        "all DROP-ROWFIX. Nothing uses it after the squash: delete it with them. Underscore-named, so the loader "
        "never took it for a migration.",
}
HOOKS = {
    "apps.core.apps.make_the_numbering_row": "Makes DocumentNumbering pk=1 after every migrate. Stays; covers C4.",
    "apps.core.ledger_log.grant_after_migrate": "After every migrate: log, guards, a trigger on every product table, "
        "grants. Only where core_ledgerchange exists (present(), ledger_log.py:249-250): C2 must make it or this does "
        "nothing. Stays.",
    "apps.purchasing.msme.keep_unkept_due_dates": "Fills terms_due_date and accepted_on on posted bills from before "
        "purchasing 0090/0091 (msme.py:286). Nothing to do on a fresh DB. Stays, harmless.",
}
READERS = {
    "apps/core/chatter.py": "rule_arrived() reads the django_migrations row core 0047_followup_raised_by_a_rule "
        "(chatter.py:138-150) for go_live_check's line on to-dos from before the rule. CHECK: see open questions.",
    "apps/core/ledger_log.py": "Names django_migrations only to leave it out of the triggers (ledger_log.py:46-47); "
        "reads nothing.",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    out = pathlib.Path(sys.argv[1])
    loader = MigrationLoader(None, ignore_no_migrations=True)
    ops = {}
    for key, (cls, reason, carry) in DECISIONS.items():
        app, rest = key.split("/")
        name, index = rest.split("#")
        mig = loader.disk_migrations[(app, name)]
        path = pathlib.Path(sys.modules[mig.__module__].__file__)
        ops[key] = {"class": cls, "op_class": type(mig.operations[int(index)]).__name__, "reason": reason,
                    "carry": carry, "sha256": sha(path)}
    root = pathlib.Path.cwd()
    data = {
        "tree": os.popen("git rev-parse HEAD").read().strip(),
        "operations": ops,
        "helpers": {k: {"reason": v, "sha256": sha(root / k)} for k, v in HELPERS.items()},
        "post_migrate": HOOKS,
        "migration_name_readers": READERS,
    }
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    counts = {}
    for entry in ops.values():
        counts[entry["class"]] = counts.get(entry["class"], 0) + 1
    print(f"{out}: {len(ops)} operations {json.dumps(dict(sorted(counts.items())))}")


if __name__ == "__main__":
    main()
