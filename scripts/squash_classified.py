"""
The classification scripts/squash_migrations.py reads (O879): every special operation of the migration history the
squash replaces, what becomes of it, and the frozen source of what the fresh history carries.

Special means: RunPython, RunSQL, SeparateDatabaseAndState, an operation class the autodetector does not write, an
AddIndex of anything but a plain Index on fields, db_comment / db_collation / db_tablespace, managed=False or proxy,
AlterModelTable(Comment), and any operation whose deconstruction names project code outside a migrations package (a
model base, an upload_to, a field class). The script finds them all and refuses, naming each, while one is not here.

Verdicts:
- carry-schema  a database object no model describes; the fresh history makes it in its `_special` migration.
- carry-seed    a row a fresh database must have from its first migrate; carried the same way.
- drop          a change to rows that existed when it ran (a backfill, a seal, a mark, a pre-check): a database
                built from the fresh history has no such rows, and one built before the squash ran it already.
- regenerated   a schema operation that names project code: makemigrations writes it again from the models.

A classified file is pinned by its sha256: an old migration edited after it was read is refused until read again.
After wave 3 (or any later tip), run `scripts/squash_migrations.py --check`: each new special operation, helper,
post_migrate hook or reader of django_migrations is named; read it, add its line here, and run again.
"""

SQUASH_NAME = "squashed_2026"
# An annotated tag on the last commit with the old history, made before the squash runs and pushed with it: a
# database stopped part-way through the old history checks it out and migrates there first (squash_guard, RUNBOOK).
# The script refuses to squash until the tag names HEAD. apps/core/squash_guard.py names it in its refusal.
SQUASH_TAG = "pre-squash-2026"

CARRY_SCHEMA, CARRY_SEED, DROP, REGENERATED = "carry-schema", "carry-seed", "drop", "regenerated"
VERDICTS = (CARRY_SCHEMA, CARRY_SEED, DROP, REGENERATED)

_EMPTY = "a fresh database has no such rows"

# "app/migration#operation index": (verdict, reason).
OPERATIONS = {
    "accounting/0016_list_indexes#2": (CARRY_SCHEMA, "pg_trgm and 5 GIN trigram indexes behind ?search= "
                                       "(apps/core/trigram.py); no model Meta declares them"),
    "accounting/0023_account_holds_money#1": (DROP, "marks holds_money on accounts existing payments named; "
                                              "setup_indian_books makes accounts so marked"),
    "accounting/0030_tds_rates_by_date#0": (REGENERATED, "TdsRate's base apps.accounting.dated_rates.DatedRate"),
    "accounting/0030_tds_rates_by_date#7": (DROP, "one TdsRate per existing TdsSection; statutory_load makes "
                                            "sections and rates together"),
    "accounting/0033_reverse_charge_waiting_account_cutover#0": (
        DROP, "the waiting account on existing reverse-charge taxes; setup_indian_books sets it on new books"),
    "accounting/0035_tcs_declaration_form_follows_its_date#1": (DROP, "re-names existing declarations' form; save() "
                                                                "sets it on every new row"),
    "accounting/0039_bank_rate#0": (REGENERATED, "BankRate's base DatedRate (a table only: it seeds nothing)"),
    "accounting/0054_tds_thresholds_dated#4": (DROP, "copies each existing TDS rate row's thresholds from its "
                                               "section (L14); " + _EMPTY + ", and TdsRate.save() gives a new "
                                               "row its section's"),
    "accounting/0055_duedaterule_tdsfigure_tdsstatement#0": (REGENERATED, "DueDateRule's base DatedRate (a table "
                                                             "only: its rows come from statutory/due_dates.csv when "
                                                             "first read)"),
    "accounting/0055_duedaterule_tdsfigure_tdsstatement#1": (REGENERATED, "TdsFigure's base DatedRate (a table "
                                                             "only: its rows come from statutory/tds_figures.csv "
                                                             "when first read)"),
    "assets/0007_what_each_asset_stands_on#3": (DROP, "freezes accounts and method on existing assets; " + _EMPTY),
    "assets/0008_tax_depreciation_by_block#4": (REGENERATED, "a model based on DatedRate (rows come from "
                                                "load_tax_depreciation_rates)"),
    "assets/0011_residual_justification_kept#1": (DROP, "keeps the category's residual justification on existing "
                                                  "assets in service or disposed of; " + _EMPTY + ", and a "
                                                  "draft keeps one as it goes into service "
                                                  "(FixedAsset._settle_schedule_ii)"),
    "core/0017_sequence_counter_per_year#1": (DROP, "copies existing yearly counters; " + _EMPTY),
    "core/0023_attachments#0": (REGENERATED, "upload_to=apps.core.attachments._path"),
    "core/0033_kept_credentials_digested#1": (DROP, "digests existing kept passwords; no migration makes a User"),
    "core/0034_kept_credentials_at_the_event#3": (DROP, "re-keeps existing kept credentials; " + _EMPTY),
    "core/0038_guarded_rights_seeded#0": (CARRY_SEED, "13 GuardedRight rows on file from the first migrate, before "
                                          "setup_roles (review F3, F10); merged with 0055 into GUARDED"),
    "core/0041_secondfactor_sealed_secret#1": (DROP, "seals existing second-factor secrets; " + _EMPTY),
    "core/0042_documentnumbering#1": (CARRY_SEED, "the DocumentNumbering row pk=1 (O257), for a migrate that "
                                      "sends no post_migrate"),
    "core/0043_edit_log#0": (REGENERATED, "LedgerChange, managed=False, decoder ledger_log._Exact; the table is the "
                             "web carry's"),
    "core/0055_guarded_rights_added#0": (CARRY_SEED, "4 more GuardedRight rows; with 0038's, "
                                         "setup_roles.SECOND_FACTOR's 17"),
    "core/0063_one_unread_notification_a_key#0": (DROP, "puts away all but the newest of a person's unread "
                                                  "notifications under a key before the constraint (O856); "
                                                  + _EMPTY + ", and the constraint is in Meta"),
    "gst/0012_kept_as_issued#4": (DROP, "fills existing self-invoices and vouchers from the day's settings; "
                                  + _EMPTY),
    "gst/0019_dated_figures_and_rates#0": (REGENERATED, "GstFigure's base DatedRate"),
    "gst/0019_dated_figures_and_rates#1": (REGENERATED, "GstRate's base DatedRate (a table only: it seeds nothing)"),
    "gst/0019_dated_figures_and_rates#2": (CARRY_SEED, "the 13 dated GST figures the set-off and the e-invoice held "
                                           "in their code until L14, confirmed on the day of the build; frozen in "
                                           "the migration, so a later edit of statutory/gst_figures.csv changes no "
                                           "database"),
    "hr/0009_statutory_contributions#12": (DROP, "posted_liability_account on lines of posted pay runs; " + _EMPTY),
    "hr/0019_claims_paid_from_hold_money#0": (DROP, "marks holds_money on accounts existing claims were paid from"),
    "hr/0021_a_claim_keeps_every_entry_it_posted#1": (DROP, "links existing claims to their entries; " + _EMPTY),
    "hr/0034_esi_reads_the_dated_rates#0": (DROP, "clears existing ESI components' ceilings; " + _EMPTY),
    "hr/0043_punched_days_a_hand_corrected#0": (DROP, "re-marks hand-corrected punched days; " + _EMPTY),
    "hr/0045_seal_a_persons_particulars#0": (REGENERATED, "apps.core.sealed.SealedCharField (a text column)"),
    "hr/0045_seal_a_persons_particulars#1": (REGENERATED, "apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#2": (REGENERATED, "apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#3": (REGENERATED, "apps.core.sealed.SealedDateField"),
    "hr/0045_seal_a_persons_particulars#4": (REGENERATED, "apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#5": (REGENERATED, "apps.core.sealed.SealedCharField"),
    "hr/0045_seal_a_persons_particulars#6": (DROP, "seals existing plaintext and scrubs the edit log; the field "
                                             "seals every value it saves"),
    "inventory/0009_stockmovement_document_quantity_stockmovement_uom_and_more#2": (DROP, "uom and document quantity "
                                                                                    "on existing movements"),
    "inventory/0030_refold_company_wide_valuation#0": (DROP, "deletes valuation snapshots, a cache; " + _EMPTY),
    "inventory/0033_list_indexes#3": (CARRY_SCHEMA, "pg_trgm and 3 GIN trigram indexes behind ?search=; no model "
                                      "Meta declares them"),
    "inventory/0037_refold_below_zero_fifo_and_specific#0": (DROP, "deletes FIFO and specific snapshots, a cache"),
    "inventory/0039_moved_from#1": (DROP, "moved_from on existing arrivals; " + _EMPTY),
    "inventory/0040_movement_money#1": (DROP, "each existing movement's money by replay; " + _EMPTY),
    "inventory/0047_reason_follows_books_opening#1": (DROP, "the existing OPENING reason; setup_stores makes it so"),
    "inventory/0052_movement_booked_on#1": (DROP, "booked_on on existing movements; new rows set it"),
    "inventory/0063_stockmovement_gives_back#1": (DROP, "gives_back on existing returns to stores; " + _EMPTY),
    "manufacturing/0001_initial#3": (REGENERATED, "base apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0001_initial#4": (REGENERATED, "base apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0001_initial#5": (REGENERATED, "base apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0032_fold_thread_colours_solvents#14": (DROP, "folds print colours on existing specifications"),
    "manufacturing/0033_coating_blend#1": (DROP, "a coating line per existing specification; " + _EMPTY),
    "manufacturing/0059_liner_line#1": (REGENERATED, "base apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0059_liner_line#2": (REGENERATED, "base apps.manufacturing.woven.SpecificationMixin"),
    "manufacturing/0078_workorder_wip_account#1": (DROP, "freezes wip_account on existing runs; " + _EMPTY),
    "manufacturing/0086_scale_readings_are_the_bridges#0": (DROP, "moves add_scalereading off existing groups, and "
                                                            "also makes the Scale bridge group on a fresh database; "
                                                            "setup_roles makes that group with that right at every "
                                                            "start (deploy/entrypoint.sh), and the tests that use it "
                                                            "call setup_roles first"),
    "manufacturing/0088_scale_reading_names_its_weighing#3": (DROP, "repairs columns of a never-released draft; none "
                                                              "on a database built from the released history"),
    "manufacturing/0089_shift_code_unique_whatever_the_case#0": (DROP, "pre-check on existing shifts; the constraint "
                                                                 "is in Meta"),
    "manufacturing/0090_work_centre_rate_positive#0": (DROP, "pre-check on existing work centres; the constraint is "
                                                       "in Meta"),
    "manufacturing/0099_photo_checks#4": (REGENERATED, "upload_to=apps.manufacturing.photo_checks._path"),
    "manufacturing/0100_print_design_artwork#1": (DROP, "moves the approval of existing print designs to the "
                                                  "customer's artwork in sales (O822), making an artwork where none "
                                                  "stood; " + _EMPTY),
    "manufacturing/0101_counter_reading_taken_and_running#2": (DROP, "the run on the machine on existing counter "
                                                               "readings (O813); " + _EMPTY),
    "purchasing/0044_list_indexes#3": (CARRY_SCHEMA, "pg_trgm and 6 GIN trigram indexes behind ?search=; no model "
                                       "Meta declares them"),
    "purchasing/0058_challans_paid_from_hold_money#0": (DROP, "marks holds_money on accounts existing challans were "
                                                        "paid from"),
    "purchasing/0060_allocation_dated_on_its_own_day#1": (DROP, "BillPayment.date from its payment; " + _EMPTY),
    "purchasing/0061_bill_keeps_its_msme_category#1": (DROP, "msme_category on posted bills; " + _EMPTY),
    "purchasing/0063_a_supplier_credit_note_is_one_in_its_year#3": (DROP, "supplier_note_key on existing notes; "
                                                                    + _EMPTY),
    "purchasing/0074_posted_account#1": (DROP, "posted_account on existing TDS deductions; " + _EMPTY),
    "purchasing/0076_a_vendor_invoice_is_one_in_its_year#2": (DROP, "reference_key on existing bills; " + _EMPTY),
    "purchasing/0079_document_numbers_keyed_by_one_rule#0": (DROP, "re-keys every existing bill; " + _EMPTY),
    "purchasing/0081_approved_figures_in_base#0": (DROP, "approved figures in base on existing orders; " + _EMPTY),
    "purchasing/0082_billlinetax_owed_account#1": (DROP, "owed_account on existing bill line taxes; " + _EMPTY),
    "purchasing/0083_billlinetax_credit_accounts#3": (DROP, "credit accounts on existing bill line taxes; " + _EMPTY),
    "purchasing/0087_customs_valuation_defaults#0": (CARRY_SEED, "the CustomsValuationDefault row of 26 Sep 2017; "
                                                     "nothing else makes it and CustomsValuationDefault.on() refuses "
                                                     "without one"),
    "purchasing/0089_taxes_taken_under#3": (DROP, "taxes_taken_under on existing bills and orders; " + _EMPTY),
    "purchasing/0090_bill_keeps_its_terms_due_date#1": (DROP, "terms_due_date on existing bills; " + _EMPTY),
    "purchasing/0093_a_discount_a_row#1": (DROP, "a BillDiscount per existing bill's discount; " + _EMPTY),
    "purchasing/0095_what_a_note_undid_of_each_discount#2": (DROP, "undone_amount on existing discounts; " + _EMPTY),
    "purchasing/0098_deduction_at_a_nil_rate#3": (DROP, "reversed_on on existing deductions; " + _EMPTY),
    "purchasing/0098_deduction_at_a_nil_rate#5": (DROP, "forward a noop; its backward refusal has nothing to guard "
                                                  "in a fresh history"),
    "purchasing/0111_obligation_rules_loaded#0": (CARRY_SEED, "the two export obligation rules of the Foreign Trade "
                                                  "Policy 2023 (advance, EPCG), unconfirmed: nothing else makes "
                                                  "them, and a licence is issued under the rule on its day"),
    "purchasing/0112_purchase_order_keeps_its_rate#1": (DROP, "the exchange rate on existing confirmed orders "
                                                        "(O825); " + _EMPTY + ", and confirm() keeps it"),
    "purchasing/0113_purchase_order_remembers_its_bay#1": (DROP, "the consignment bay on existing draws (O828); "
                                                           + _EMPTY + ", and the draw keeps it"),
    "sales/0032_return_allocations#0": (DROP, "allocations for existing posted returns; " + _EMPTY),
    "sales/0037_order_line_tolerance#7": (DROP, "tolerance 0 on existing order lines; " + _EMPTY),
    "sales/0043_list_indexes#4": (CARRY_SCHEMA, "pg_trgm and 8 GIN trigram indexes behind ?search=; no model Meta "
                                  "declares them"),
    "sales/0046_customer_sales_rep#2": (DROP, "view_every_customer to existing readers; Meta.permissions makes the "
                                        "permission and setup_roles gives it"),
    "sales/0063_allocation_dated_on_its_own_day#1": (DROP, "InvoicePayment.date from its payment; " + _EMPTY),
    "sales/0065_seed_approved_figures#0": (DROP, "despite the name, figures on existing approved orders; " + _EMPTY),
    "sales/0067_seed_charge_lines_by_name#0": (DROP, "despite the name, charge lines on orders 0065 filled; "
                                               + _EMPTY),
    "sales/0071_posted_account#1": (DROP, "posted_account on existing TCS collections; " + _EMPTY),
    "sales/0072_tcs_section_by_date#1": (DROP, "section_code on existing TCS collections; " + _EMPTY),
    "sales/0075_tcs_codes_kept#2": (DROP, "codes on existing collections and challans; " + _EMPTY),
    "sales/0077_one_opportunity_an_order#0": (DROP, "pre-check on existing opportunities; the constraint is in Meta"),
    "sales/0079_b2cl_limit_filled#0": (DROP, "b2cl_limit on posted invoices; " + _EMPTY),
    "sales/0080_approved_figures_in_base#0": (DROP, "approved figures in base on existing orders; " + _EMPTY),
    "sales/0084_taxes_taken_under#4": (DROP, "taxes_taken_under on existing documents; " + _EMPTY),
    "sales/0086_a_discount_a_row#1": (DROP, "an InvoiceDiscount per existing invoice's discount; " + _EMPTY),
    "sales/0088_what_a_note_undid_of_each_discount#2": (DROP, "undone_amount on existing discounts; " + _EMPTY),
    "sales/0088_what_a_note_undid_of_each_discount#4": (DROP, "undone_amount on existing write-offs; " + _EMPTY),
    "sales/0103_returns_made_before_replacements_count_as_credited#0": (DROP, "credited on existing posted returns; "
                                                                        + _EMPTY),
    "sales/0111_export_papers#7": (REGENERATED, "ExportIgst's base apps.accounting.restatement.AsksTheRestatement, a "
                                   "mixin the fresh history leaves out"),
    "sales/0112_realisation_period_loaded#0": (CARRY_SEED, "the realisation period of FEMA 23(R)/2015-RB, nine "
                                               "months from 12 January 2016, unconfirmed: nothing else makes it"),
    "web/0001_books_change_log#0": (CARRY_SCHEMA, "the books' change log: core_ledgerchange, its functions and guard "
                                    "triggers, a trigger on the books tables (apps/core/ledger_log.py)"),
    "web/0002_books_log_two_roles#0": (CARRY_SCHEMA, "the trigger function as SECURITY DEFINER and the application's "
                                       "role with its grants (grant_app)"),
    "web/0003_every_table_logged#0": (CARRY_SCHEMA, "the trigger on every product table, found by introspection"),
}

# The sha256 of each file holding a classified operation, as it was read.
FILES = {
    "accounting/0016_list_indexes": "6ce1f9e46fc5b5aba478dbced74084cc144e605939406b4e137a02c733ffb569",
    "accounting/0023_account_holds_money": "e7eb8eb65038f960e360578c4e7162c3f6ad06ad24447b2f21f2e72b25804f26",
    "accounting/0030_tds_rates_by_date": "4aac87b3037c9cf6a9cb625f17aaba5e40d6c71197cfae30b9c01045b2186d50",
    "accounting/0033_reverse_charge_waiting_account_cutover":
        "cc62ac82d445d93050527c251860ac81825dbc15e037bcabb61eb6d9ee144577",
    "accounting/0035_tcs_declaration_form_follows_its_date":
        "bf5bae2c591210a75484f4be0087deb340680404a02ea3d3d81f6289f33de5bb",
    "accounting/0039_bank_rate": "c528495b9d0f6e3397b9321d67d87358b060fa4b52e5279a0101a2b6e9ae6c87",
    "accounting/0054_tds_thresholds_dated": "10f7e96e38efe33265225f35469cd1c5745831a442a29e7cb6ee9897b7f6aad8",
    "accounting/0055_duedaterule_tdsfigure_tdsstatement":
        "5967add3f296592f85892c3a4d13af50e7b75df774959853590c7f5d0a85195c",
    "assets/0007_what_each_asset_stands_on": "c0c97a0f08fcb9b5916c9f6ce3d74faa6002bca22ffadce64ba07091d0637df2",
    "assets/0008_tax_depreciation_by_block": "fa0f74818391ae7ca0bfb196d013128e878d051f95ed4cf2d4c8881d74e7c428",
    "assets/0011_residual_justification_kept": "6383161b5fc63213afbff964ba4af089ea67cf308ab52e0354c000f15e216d8a",
    "core/0017_sequence_counter_per_year": "8b30f64f2888388b221165e0cc23169a7e321c1600a7700d1eb6cc8bdc91cc46",
    "core/0023_attachments": "3bdeb1bf86ff18023b34706d242a1341f3aa6f85eecf8b74b62ba5281c065c7c",
    "core/0033_kept_credentials_digested": "356f090bbcda04280d7b726a27d00547bc149c4f8ea22922e8e6e08f561dd785",
    "core/0034_kept_credentials_at_the_event": "aa628288b1799975c6e1b0286a8519c9e5b3fab816f072c6e69661c97663d88f",
    "core/0038_guarded_rights_seeded": "38171ee3b23b7cd9e68c95878344e9f3c891435c2fed63298eadec8d7b2e5a94",
    "core/0041_secondfactor_sealed_secret": "b646f64096ca1d568d92635c5903a389746fbcb7072dcab8fdd5e65df7cd95db",
    "core/0042_documentnumbering": "74450db0474ecaa088b10c029c1d87bfe85c5f0945a128aacbc03ce3f664a687",
    "core/0043_edit_log": "ff7bcd30bcce2517756191d43d88e3841477db10d8b45a33b8e3db0ad7871e42",
    "core/0055_guarded_rights_added": "f1a74dc5c8562b24731b1a6d9520b7728a3578485f50c2c7c189c0eeb6cd8f4e",
    "core/0063_one_unread_notification_a_key": "33a9658eff81543902ee157d34001d5efc8c2d0ec0bf266d1a91aa033f5a1223",
    "gst/0012_kept_as_issued": "1e38701dffe94d465df700329b4be2dc43343d21cdfbef50421630af1459706c",
    "gst/0019_dated_figures_and_rates": "aaeb9203a1cb96fc741b959a1f437f84396a1b477eaf695b4091ea70142437a6",
    "hr/0009_statutory_contributions": "d6b058173e438568ee3375f68794d5268ea59ba1cd44b6650718111bad1ae18e",
    "hr/0019_claims_paid_from_hold_money": "38a17c03927e983bad6795aba9205634134aefd21139809965d929828bc5cae0",
    "hr/0021_a_claim_keeps_every_entry_it_posted": "eb896e8d4615ad5ea6a4df4b51f843f07b8a97e2747425202520ca70a89ae8eb",
    "hr/0034_esi_reads_the_dated_rates": "54e607b8e20379bfb702cc6c17d7147a91c5ff0ab076af640336d5e2712db5ea",
    "hr/0043_punched_days_a_hand_corrected": "cc6f261513417f4f1ae52a648c968d24ffe2f62dbe139b66ee59a0d0c7eb35fa",
    "hr/0045_seal_a_persons_particulars": "b1a82eb3175cd4b6047cbdeebfb602a291bfaf6d5382dcb339f695c737468806",
    "inventory/0009_stockmovement_document_quantity_stockmovement_uom_and_more":
        "cf693beaa89bb450379f60f66e2c7e67447b0cc2f036c8925279b22496f666d2",
    "inventory/0030_refold_company_wide_valuation":
        "780882878bd14d5e31e1abe9874958ab616a4eb1a5fda1ecbac188b6b11e3658",
    "inventory/0033_list_indexes": "bb242615d5635634a8734873b6b52229882d602effeca835e590c56525643c9f",
    "inventory/0037_refold_below_zero_fifo_and_specific":
        "ab8a5467d96314fa6ed062c008a8fb0a49f9cae881759e01785309e09eadedcc",
    "inventory/0039_moved_from": "75be328ee149bcdeff7935800d170beea09f8120bf6d9d0830d7f59df6486912",
    "inventory/0040_movement_money": "86e4cd928b56a9b46e12489c41f12081a1cb2178645cbd242d36333b09f1c0de",
    "inventory/0047_reason_follows_books_opening": "def624eca90156cd6e276a6d7bf6cd47904fff5483a45f34bcc556ad3d24ac25",
    "inventory/0052_movement_booked_on": "5c76314276a309428c17fb3f8f645502d1155264564c8e9e7be8e3dfd546a052",
    "inventory/0063_stockmovement_gives_back": "1012859c881555a4cb6d71fdbca21be563d650f3992ccc6233b24bcf59565788",
    "manufacturing/0001_initial": "43681262353d4c571aec3ba2be587c3f03c7f7c6dc52d01c3ba330f094c14ecb",
    "manufacturing/0032_fold_thread_colours_solvents":
        "43adfae480bbadec848328ec81b45535d6829fe1654aa4a9f3c9e27a18538fc4",
    "manufacturing/0033_coating_blend": "85f37bee3e679d913bc3bd43f07a8192625ff2e20c0f100c5e131385d3a57a1a",
    "manufacturing/0059_liner_line": "ff0b21f639127ee9c019b828368c3dcefef44d231d3dceb90637462b3fdcf2ab",
    "manufacturing/0078_workorder_wip_account": "efb84145cd16a5fbea3c5f7e8ab3b0fc7bafc98e6b9dbda77093eeb5115a7f6a",
    "manufacturing/0086_scale_readings_are_the_bridges":
        "d0f99b9b57665daef757697ca4682e26e5e7de1139768d0ef63d138393b00d44",
    "manufacturing/0088_scale_reading_names_its_weighing":
        "5b7cc6e33d74ec0f3506003a673b0c7388621573b4697def9a46d914d983ab75",
    "manufacturing/0089_shift_code_unique_whatever_the_case":
        "65df772385e5dc70805061e58c726374019e68785bd2941b01ffd2031d9f4d7c",
    "manufacturing/0090_work_centre_rate_positive":
        "e3d094625196477b7141e917945120ca05520979bbdea6f0cd4007d6295979b9",
    "manufacturing/0099_photo_checks": "9a6a9faa8620dd49821e3ac1ea06178bc8e287cab988a4955378a687476f4cb0",
    "manufacturing/0100_print_design_artwork": "edaed023ab80a0cb040914dfe06ec92dd791d9ca73b0f1e28dfc08be4af94656",
    "manufacturing/0101_counter_reading_taken_and_running":
        "7ba6f87a98c01b7b67d7cef4e6218498edade1072720f3bb16c104072535a1f1",
    "purchasing/0044_list_indexes": "fe917b34e543c0eb59f7825683b0085d36b154ad5bb041ac74db70e039ea97c1",
    "purchasing/0058_challans_paid_from_hold_money":
        "930c8d120209a78b4b933dfa830b2c2cbda364631acb3f306ca162e1c289d938",
    "purchasing/0060_allocation_dated_on_its_own_day":
        "b2541566f3788c950f002c23c2762d28ba26289e6e874bf7d60734c2c046f571",
    "purchasing/0061_bill_keeps_its_msme_category":
        "6e9de821cc6925c255d4e2eade5d6c90387a5993024c3096ab0f5e741258c899",
    "purchasing/0063_a_supplier_credit_note_is_one_in_its_year":
        "22a774b1a009df50487ef3ccb202cf949674c49ff4aae53308b57e87454679ad",
    "purchasing/0074_posted_account": "ec75fdf9c0da9f3f909687ee502f3e66c50fa851626bef184c90eae36a3f3229",
    "purchasing/0076_a_vendor_invoice_is_one_in_its_year":
        "724658daefe6fe2971e5e1b50563613179c2412c18e2b99aa73ff1bf2ab77e0a",
    "purchasing/0079_document_numbers_keyed_by_one_rule":
        "7f88ef347d18c1013a0f8a1b0557659befacec6686ff410de38511aa02479ff7",
    "purchasing/0081_approved_figures_in_base": "32aa996a7b6d83f704118578cefc1df86fd778d174dd5a713439c37777aa39c8",
    "purchasing/0082_billlinetax_owed_account": "17783acd55138d34a2addd4f4b50de9c6053c7665f34f55d79bde351f5a7dd50",
    "purchasing/0083_billlinetax_credit_accounts": "c3a26067a241438b49dd163bccb6fbe5ca6a6e2a2be3be71fd7c883a856ccb50",
    "purchasing/0087_customs_valuation_defaults": "cea94f2417068d14af4d942fa897ca370e3da59500bd69db42ff56d709b5accc",
    "purchasing/0089_taxes_taken_under": "6ccb7a294c5b92263e12456a11dd9580eea6882a8130d2ccf55850ac1f7b90c9",
    "purchasing/0090_bill_keeps_its_terms_due_date":
        "db575658b9c4b3b88160617c94a928213e334a915b8d06f9575af66e4c98738d",
    "purchasing/0093_a_discount_a_row": "d76e22ab1536e3ccb25569f6ec15aa5a98e9512a0d5f635c02207e962123e0d6",
    "purchasing/0095_what_a_note_undid_of_each_discount":
        "5048ba05974027c57c3d61683ba0db9806bba9d41bc0a44525a4d8c112350cc4",
    "purchasing/0098_deduction_at_a_nil_rate": "14a3ea2da67981d373dacf3b015dbddb34d2aba4c6ac6b4af330d4b335bfee8f",
    "purchasing/0111_obligation_rules_loaded": "072781a10466f38eac3cce88f3813c6cab76abda3784ca31de77fe36db863f46",
    "purchasing/0112_purchase_order_keeps_its_rate":
        "2dd7e29f85f2db9bf20d6c8eaa01321e3a7e99fc6be30e80a8af91f0311d2a48",
    "purchasing/0113_purchase_order_remembers_its_bay":
        "b5f2a17d5b66b2d4590a39b0dd4fe53a8a12267af2a83424d0645310fa9e0457",
    "sales/0032_return_allocations": "c21e15d7e50ed0b37203594fc513bfee6aa151d33eef1837f2bc5e69b77e67b8",
    "sales/0037_order_line_tolerance": "1f375def811f5383bdfd320ef8fd16d519930549bbf17142bbd3ed8339f01741",
    "sales/0043_list_indexes": "1de80258a8c3242136b22e188e8de81a975ac56533768c7f6463d16c1e46d02c",
    "sales/0046_customer_sales_rep": "321779bcc360dc8a8bf94dc773b06ba2cb65daa62c114468c7ed11817c2e1b9b",
    "sales/0063_allocation_dated_on_its_own_day": "f01163bc7ac4136f2f266d5710725d5c12a3b0fe76af90ce1c442a92c1ce76a1",
    "sales/0065_seed_approved_figures": "8a010f7db48d2cbd705c7c0d75468ce1fe79b69806fc632c6170e57e0abc8027",
    "sales/0067_seed_charge_lines_by_name": "73601ff854ae8a555d1896d53fc631b23cfd7022de33e5ee9d306516c465c7bc",
    "sales/0071_posted_account": "fd5fef7d8208f91eb6fa21c5274017da8a4a2368a797449b1853c504132cbcb2",
    "sales/0072_tcs_section_by_date": "1d1903281e774a6314f615588ba18e336926da3be4abea3d9254c5060a7b330f",
    "sales/0075_tcs_codes_kept": "82572f79fb72a71b77b199c035e2066203fbdc70dff81d82c3f7c429a18a4330",
    "sales/0077_one_opportunity_an_order": "cd1b7c8a078a9c143bbc7ce9daf2a6042b1f9b05ee73d63f7007285b2c5981c1",
    "sales/0079_b2cl_limit_filled": "9ac2c1dad84d6066d4e150235f010629c84cbd258d54c07c475537ccf94cd968",
    "sales/0080_approved_figures_in_base": "797988732d445c78b7756ec95f5ce7ea03950994c5dd36ec6a36ab18514960e7",
    "sales/0084_taxes_taken_under": "9111784319482f710cf5b3d9d2d8bde2a068d4ced729a5cb68738ed762ab8041",
    "sales/0086_a_discount_a_row": "22ef7c19f036982a910bf5423635e83f4ea868551f3b4f5f6da654144fc7c280",
    "sales/0088_what_a_note_undid_of_each_discount":
        "526ad376a855de0157859febbb157e9e93bb36f081158f681304c3feeef44a67",
    "sales/0103_returns_made_before_replacements_count_as_credited":
        "78add12d4629fe4fb4ca14b4b8cd7cdba746015946e66b1e4aab2295ad363315",
    "sales/0111_export_papers": "93709ef445a9e272d8bef706ca149c9948ed6ef2346e1e34921dfedb3ec00e3a",
    "sales/0112_realisation_period_loaded": "c03e3f2c571efede9fcba85fd49a83a88b0e51463746d1509fc3b5d6ec0c56bd",
    "web/0001_books_change_log": "75f20e7cf8b7ab5cb10db50c0befc8a125a408ab5b448e58e7ce3ed4364a3c71",
    "web/0002_books_log_two_roles": "412df861b195dbda566b064262d1a27b00b7f264149bb2498ee1a5676aca9597",
    "web/0003_every_table_logged": "17aa04076bed4937545dca936c4fd2c144750b7fde6a041f14ccebce6cfa3495",
}

# Modules inside a migrations package that are not migrations: (what the squash does, why, sha256).
HELPERS = {
    "apps/accounting/migrations/_holds_money.py": (
        "delete", "mark(), used only by accounting 0023, hr 0019 and purchasing 0058, all dropped",
        "e8ef1380a68649e54433bf53a2dbeacc4149342efa2c86fbf74798874a48fdb7"),
}

# pre_migrate and post_migrate receivers of the project: a seed or schema path outside the migrations.
HOOKS = {
    "apps.core.apps.make_the_numbering_row": "DocumentNumbering pk=1 after every migrate; stays (the core carry "
                                             "makes it for a migrate that sends no signal)",
    "apps.core.ledger_log.grant_after_migrate": "the log, its guards, a trigger on every product table and the "
                                                "grants after every migrate; does nothing until the web carry has "
                                                "made core_ledgerchange",
    "apps.purchasing.msme.keep_unkept_due_dates": "terms' days on bills posted before purchasing 0090; stays for a "
                                                  "database built before the squash, nothing to do on a fresh one",
}

# A hook or reader listed here and not (or no longer) in the tree is not an error: only an unlisted one is.

# Migrations shaped beyond a plain Migration (scripts/squash_migrations.py, shape_problems), keyed
# "app/migration:what" (class <Name>, Migration base, Migration.<name>, run_before, atomic, replaces), with why the
# fresh history may do without it. The file is pinned in FILES like an operation's. The history to e27f4937 has none.
SHAPES = {}

# Project code the fresh history names, and why it may: each is imported by every build from nothing, so renaming
# or moving it breaks them all, and after the first real database only another squash could undo that. Plain
# mixins are left out of the models' bases (leave_out_mixins), so what stays is what a migration cannot do
# without. The script refuses one the fresh history would name that is not here, and one here it would not name.
# The rule for each: it keeps its name and keeps working at the squash's place in the history, for as long as a
# database may be built from it.
FRESH_REFS = {
    "apps.core.sealed.SealedCharField": "the field class of hr's sealed particulars (a text column); a custom field "
                                        "is imported by the migrations that use it",
    "apps.core.sealed.SealedDateField": "the field class of hr's sealed date of birth",
    "apps.core.attachments._path": "Attachment.file's upload_to",
    "apps.manufacturing.photo_checks._path": "the photo check's upload_to",
    "apps.core.ledger_log._Exact": "LedgerChange's JSON decoder (unmanaged; the table is the web carry's)",
    "apps.core.trigram.trigram_indexes": "the trigram carries (accounting, inventory, purchasing, sales) call it, "
                                         "as the history did; its _name() must keep giving the names "
                                         "tests_fresh_build pins, or fresh and existing databases part",
    "apps.core.ledger_log.create": "the web carry makes the change log with the live code, as post_migrate does "
                                   "after every migrate; CREATE_LOG must keep working on the tables as they stand at "
                                   "web's special migration (it runs before any later migration)",
    "apps.core.ledger_log.grant_app": "the web carry grants the application's role with the live code",
    "apps.core.ledger_log.drop": "the web carry's reverse",
    "apps.core.ledger_log.product_tables": "the web carry's reverse finds the tables by introspection",
}

# Project code (not tests, not migrations) that reads django_migrations at run time.
NAME_READERS = {
    "apps/core/chatter.py": "rule_arrived() reads when core 0047 reached this database; under `replaces` a fresh "
                            "database records it at its build, so it still answers",
    "apps/core/ledger_log.py": "names django_migrations only to leave it out of the triggers",
    "apps/core/squash_guard.py": "refuses a migrate on a database that stopped part-way through the history the "
                                 "squash replaced",
}

# What the fresh history carries, one `_special` migration an app after its last fresh one. `carries`: the
# operations it stands for (each carry-* entry exactly once); `needs`: dependencies beyond that app's last fresh
# migration (EVERY_APP: the last fresh migration of every other project app); `body`: module-level source;
# `operations`: the source of its operations list. Frozen: read again from the files above when one changes.
EVERY_APP = "every app"

_TRIGRAM_DOC = """
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.
The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from {source}; SQLite: nothing.
"""

CARRIED = {
    "accounting": {
        "carries": ["accounting/0016_list_indexes#2"],
        "needs": [],
        "doc": _TRIGRAM_DOC.format(source="accounting 0016_list_indexes"),
        "body": "from django.db import migrations\n\nfrom apps.core.trigram import trigram_indexes\n",
        "operations": """[
        trigram_indexes(
            ("accounting_payment", "number"),
            ("accounting_payment", "reference"),
            ("accounting_payment", "memo"),
            ("accounting_journalentry", "reference"),
            ("accounting_journalentry", "memo"),
        ),
    ]""",
    },
    "core": {
        "carries": ["core/0042_documentnumbering#1", "core/0038_guarded_rights_seeded#0",
                    "core/0055_guarded_rights_added#0"],
        "needs": [("auth", "0012_alter_user_first_name_max_length"),
                  ("contenttypes", "0002_remove_content_type_name")],
        "doc": """
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The company's one numbering row (O257, from core 0042): post_migrate makes it after a migrate command, and this
  makes it where none is sent (a MigrationExecutor in a test, load_demo).
- The rights that need a second factor, on file from the first migrate (review F3, F10; core 0038 and 0055), not
  only once setup_roles has run: a database migrated and not yet set up signed a Controller in on a password alone
  until they were. All of setup_roles.SECOND_FACTOR: a part would make the table non-empty and switch off the
  fallback to the setup's list (g124). A permission not made yet is made under the name Django gives it, so the
  post-migrate step finds it and makes no second one. A right added to SECOND_FACTOR later needs a migration of its
  own with its own GUARDED (tests_second_factor checks every one is on file from a migration).
""",
        "body": '''from django.db import migrations

GUARDED = [
    ("accounting", "payment", "post_payment", "Can post and void payments"),
    ("hr", "expenseclaim", "pay_expenseclaim", "Can pay an approved expense claim"),
    ("core", "partybankaccount", "add_partybankaccount", "Can add party bank account"),
    ("core", "partybankaccount", "change_partybankaccount", "Can change party bank account"),
    ("hr", "employeepaydetails", "add_employeepaydetails", "Can add employee pay details"),
    ("hr", "employeepaydetails", "change_employeepaydetails", "Can change employee pay details"),
    ("hr", "salarytransferfile", "add_salarytransferfile", "Can add salary transfer file"),
    ("hr", "salaryadvance", "add_salaryadvance", "Can add salary advance"),
    ("purchasing", "vendorprofile", "hold_vendor_payments", "Can hold or release a vendor's payments"),
    ("hr", "payslip", "view_payslip", "Can view payslip"),
    ("hr", "employeepaydetails", "view_employeepaydetails", "Can view employee pay details"),
    ("auth", "user", "change_user", "Can change user"),
    ("auth", "user", "add_user", "Can add user"),
    ("core", "partybankaccount", "confirm_partybankaccount",
     "Can confirm a party's bank account that somebody else entered or changed"),
    ("purchasing", "purchaseorder", "approve_purchaseorder", "Can approve orders that breach the spend policy"),
    ("hr", "employeepaydetails", "confirm_employeepaydetails",
     "Can confirm an employee's bank account that somebody else entered or changed"),
    ("inventory", "stockadjustment", "approve_stockadjustment",
     "Can approve a stock adjustment or count moving more than the company's limit"),
]


def make_the_row(apps, schema_editor):
    apps.get_model("core", "DocumentNumbering").objects.get_or_create(pk=1)


def seed(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    GuardedRight = apps.get_model("core", "GuardedRight")
    for app_label, model, codename, name in GUARDED:
        kind, _ = ContentType.objects.get_or_create(app_label=app_label, model=model)
        permission, _ = Permission.objects.get_or_create(content_type=kind, codename=codename,
                                                         defaults={"name": name})
        GuardedRight.objects.get_or_create(permission=permission)


def unseed(apps, schema_editor):
    GuardedRight = apps.get_model("core", "GuardedRight")
    for app_label, _model, codename, _name in GUARDED:
        GuardedRight.objects.filter(permission__content_type__app_label=app_label,
                                    permission__codename=codename).delete()
''',
        "operations": """[
        migrations.RunPython(make_the_row, migrations.RunPython.noop),
        migrations.RunPython(seed, unseed),
    ]""",
    },
    "gst": {
        "carries": ["gst/0019_dated_figures_and_rates#2"],
        "needs": [],
        "doc": """
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The GST figures the set-off and the e-invoice held in their code until L14 (gst 0019), each from the day its
  source sets, confirmed on the day of the build: the plant has paid at them. Frozen here as gst 0019 froze them,
  so a later edit of statutory/gst_figures.csv changes no database; a kind with no row here is read from that file
  when first asked (gst/figures.py).
""",
        "body": '''from decimal import Decimal

from django.db import migrations
from django.utils import timezone

# The figures the set-off and the e-invoice held in their code until L14, as they stood (statutory/gst_figures.csv on
# the day this was written): frozen here, so a later edit of the file changes no database this has run on.
CARRIED = [
    ("interest_percent", "2017-07-01", "18",
     "s.50(1) CGST Act 2017 read with Notification 13/2017-CT dated 28 June 2017: 18% a year on tax paid late, from "
     "the day after the due date. The figure the set-off held in its code until L14."),
    ("late_fee_per_day", "2017-07-01", "25",
     "s.47(1) CGST Act 2017 as waived by Notification 76/2018-CT dated 31 December 2018 (GSTR-3B): 25 a day under "
     "each of CGST and SGST. The figure the set-off held in its code until L14."),
    ("nil_late_fee_per_day", "2017-07-01", "10",
     "Notification 76/2018-CT dated 31 December 2018: 10 a day under each of CGST and SGST where the tax payable in "
     "the return is nil. The figure the code held until L14."),
    ("late_fee_ceiling_1_5", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017: at most 5,000 under each Act. Read at the return's due date."),
    ("late_fee_ceiling_1_5", "2021-07-01", "1000",
     "Notification 19/2021-CT dated 1 June 2021: aggregate turnover up to 1.5 crore, 1,000 under each Act, for "
     "periods from June 2021 (due 20 July 2021, the first due date on or after this row's day)."),
    ("late_fee_ceiling_5", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017: at most 5,000 under each Act. Read at the return's due date."),
    ("late_fee_ceiling_5", "2021-07-01", "2500",
     "Notification 19/2021-CT dated 1 June 2021: aggregate turnover above 1.5 crore up to 5 crore, 2,500 under each "
     "Act, for periods from June 2021 (due 20 July 2021)."),
    ("late_fee_ceiling_above", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017 and Notification 19/2021-CT dated 1 June 2021: aggregate turnover above 5 crore, 5,000 "
     "under each Act."),
    ("nil_late_fee_ceiling", "2017-07-01", "5000",
     "s.47(1) CGST Act 2017: at most 5,000 under each Act. Read at the return's due date."),
    ("nil_late_fee_ceiling", "2021-07-01", "250",
     "Notification 19/2021-CT dated 1 June 2021: a nil return, 250 under each Act, for periods from June 2021 (due "
     "20 July 2021)."),
    ("einvoice_report_days", "2023-11-01", "30",
     "GSTN advisory of 13 September 2023: from 1 November 2023 a taxpayer at or above the turnover below cannot "
     "report an invoice on the IRP more than 30 days after its date."),
    ("einvoice_report_turnover", "2023-11-01", "1000000000",
     "GSTN advisory of 13 September 2023: the 30-day limit applies to aggregate turnover of 100 crore or more, from "
     "1 November 2023."),
    ("einvoice_report_turnover", "2025-04-01", "100000000",
     "GSTN advisory of 5 November 2024: the 30-day limit applies to aggregate turnover of 10 crore or more, from 1 "
     "April 2025."),
]


def carry_todays_figures(apps, schema_editor):
    """Each figure from the day its source sets, confirmed on the day of the build, unless that row is there."""
    GstFigure = apps.get_model("gst", "GstFigure")
    today = timezone.localdate()
    for kind, applies_from, value, source in CARRIED:
        if not GstFigure.objects.filter(kind=kind, applies_from=applies_from).exists():
            GstFigure.objects.create(kind=kind, applies_from=applies_from, value=Decimal(value),
                                     authority=source[:255], confirmed_on=today)


def forget_them(apps, schema_editor):
    GstFigure = apps.get_model("gst", "GstFigure")
    for kind, applies_from, _value, source in CARRIED:
        GstFigure.objects.filter(kind=kind, applies_from=applies_from, authority=source[:255]).delete()
''',
        "operations": "[migrations.RunPython(carry_todays_figures, forget_them)]",
    },
    "inventory": {
        "carries": ["inventory/0033_list_indexes#3"],
        "needs": [],
        "doc": _TRIGRAM_DOC.format(source="inventory 0033_list_indexes"),
        "body": "from django.db import migrations\n\nfrom apps.core.trigram import trigram_indexes\n",
        "operations": """[
        trigram_indexes(
            ("inventory_stockmovement", "reference"),
            ("inventory_lot", "code"),
            ("inventory_lot", "supplier_reference"),
        ),
    ]""",
    },
    "purchasing": {
        "carries": ["purchasing/0044_list_indexes#3", "purchasing/0087_customs_valuation_defaults#0",
                    "purchasing/0111_obligation_rules_loaded#0"],
        "needs": [],
        "doc": """
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from purchasing 0044_list_indexes;
  SQLite: nothing.
- The customs valuation default of 26 September 2017 (purchasing 0087), unconfirmed: nothing else makes it, and
  CustomsValuationDefault.on() refuses a bill of entry without a row.
- The export obligation rules of the Foreign Trade Policy 2023 (purchasing 0111), advance and EPCG, unconfirmed
  until the accountant or the DGFT consultant confirms each: nothing else makes them, and a licence is issued under
  the rule standing on its day (ObligationRule.on).
""",
        "body": '''import datetime
from decimal import Decimal

from django.db import migrations

from apps.core.trigram import trigram_indexes

CITATION = ("Customs Valuation (Determination of Value of Imported Goods) Rules, 2007, rule 10(2), "
            "provisos (i) and (ii), as amended by Notification 91/2017-Customs (N.T.) from 26 September 2017")


def load(apps, schema_editor):
    Default = apps.get_model("purchasing", "CustomsValuationDefault")
    Default.objects.get_or_create(valid_from=datetime.date(2017, 9, 26), defaults={
        "freight_percent": Decimal("20"), "insurance_percent": Decimal("1.125"), "citation": CITATION,
        "confirmed": False})


def unload(apps, schema_editor):
    apps.get_model("purchasing", "CustomsValuationDefault").objects.filter(
        valid_from=datetime.date(2017, 9, 26), citation=CITATION).delete()


# How long a licence has to export, and an EPCG licence's multiple of the duty saved and its first block, for licences
# issued from 1 April 2023 (Foreign Trade Policy 2023). A frozen copy of purchasing.licences.RULES: unconfirmed until
# the accountant or the DGFT consultant confirms each; a later rule is a row from its day.
RULES = [
    {"kind": "advance", "valid_from": datetime.date(2023, 4, 1), "months": 18, "multiple": None,
     "first_block_months": None, "first_block_percent": None, "confirmed": False,
     "citation": "Foreign Trade Policy 2023, chapter 4 and its Handbook of Procedures: an Advance Authorisation's "
                 "export obligation fulfilled within 18 months from its date of issue (paragraph to be confirmed)"},
    {"kind": "epcg", "valid_from": datetime.date(2023, 4, 1), "months": 72, "multiple": Decimal("6"),
     "first_block_months": 48, "first_block_percent": Decimal("50"), "confirmed": False,
     "citation": "Foreign Trade Policy 2023, para 5.01(c): six times the duties, taxes and cess saved, within six "
                 "years from the date of issue; block-wise, at least half in years one to four (Handbook of "
                 "Procedures, paragraph to be confirmed)"},
]


def load_rules(apps, schema_editor):
    Rule = apps.get_model("purchasing", "ObligationRule")
    for row in RULES:
        row = dict(row)
        Rule.objects.get_or_create(kind=row.pop("kind"), valid_from=row.pop("valid_from"), defaults=row)


def unload_rules(apps, schema_editor):
    Rule = apps.get_model("purchasing", "ObligationRule")
    for row in RULES:
        Rule.objects.filter(kind=row["kind"], valid_from=row["valid_from"], citation=row["citation"]).delete()
''',
        "operations": """[
        trigram_indexes(
            ("purchasing_purchaseorder", "number"),
            ("purchasing_purchaseorder", "reference"),
            ("purchasing_bill", "number"),
            ("purchasing_bill", "reference"),
            ("purchasing_goodsreceipt", "number"),
            ("purchasing_goodsreceipt", "reference"),
        ),
        migrations.RunPython(load, unload),
        migrations.RunPython(load_rules, unload_rules),
    ]""",
    },
    "sales": {
        "carries": ["sales/0043_list_indexes#4", "sales/0112_realisation_period_loaded#0"],
        "needs": [],
        "doc": """
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from sales 0043_list_indexes; SQLite:
  nothing.
- The realisation period of an export (sales 0112), nine months from 12 January 2016, unconfirmed until the
  accountant confirms it: nothing else makes it, and an export's realisation is due by the period on its day
  (RealisationPeriod.on).
""",
        "body": '''import datetime

from django.db import migrations

from apps.core.trigram import trigram_indexes

# The period the full value of goods exported is to be realised and brought home in, from the date of export.
# Unconfirmed until the accountant confirms it: a later period the Reserve Bank allows is a row from its day.
CITATION = ("Foreign Exchange Management (Export of Goods & Services) Regulations, 2015 (FEMA 23(R)/2015-RB), "
            "regulation 9(1): nine months from the date of export, in force from 12 January 2016")
FROM = datetime.date(2016, 1, 12)


def load_period(apps, schema_editor):
    Period = apps.get_model("sales", "RealisationPeriod")
    Period.objects.get_or_create(shipped_from=FROM, defaults={"months": 9, "citation": CITATION, "confirmed": False})


def unload_period(apps, schema_editor):
    apps.get_model("sales", "RealisationPeriod").objects.filter(shipped_from=FROM, citation=CITATION).delete()
''',
        "operations": """[
        trigram_indexes(
            ("sales_invoice", "number"),
            ("sales_invoice", "reference"),
            ("sales_salesorder", "number"),
            ("sales_salesorder", "reference"),
            ("sales_delivery", "number"),
            ("sales_delivery", "reference"),
            ("sales_quotation", "number"),
            ("sales_quotation", "reference"),
        ),
        migrations.RunPython(load_period, unload_period),
    ]""",
    },
    "web": {
        "carries": ["web/0001_books_change_log#0", "web/0002_books_log_two_roles#0", "web/0003_every_table_logged#0"],
        "needs": EVERY_APP,
        "doc": """
The squash of 2026 (O879): the books' own change log on PostgreSQL (apps/core/ledger_log.py), web 0001 to 0003 in
one: the append-only table, its guards, a trigger on every table of the product, and the application's role (when
settings name one: DATABASE_URL beside DATABASE_OWNER_URL) given rows to read and write and nothing more. It calls
the live helpers, as post_migrate does again at the end of every migrate: the tables are found by introspection
and the role is read from settings. Here, not in core, because it reaches every module's tables and core depends
on none of them.

It depends on the last migration of every app as the squash wrote them, and is never moved later: a test that
migrates an app back to one of those leaves it applied. A table a later migration adds gets its trigger from
post_migrate (apps.core.apps), and the health check names a product table without one. Reverse: every product
table's trigger and the functions; the log only while it holds no row; the grants are left (revoking them would
stop the application). SQLite: nothing.
""",
        "body": '''from django.db import migrations


def forwards(apps, schema_editor):
    from django.conf import settings

    from apps.core.ledger_log import create, grant_app

    create(schema_editor.connection)
    grant_app(schema_editor.connection, settings.DATABASE_APP_ROLE, settings.DATABASE_APP_PASSWORD)


def backwards(apps, schema_editor):
    from apps.core.ledger_log import drop, product_tables

    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    drop(connection, product_tables(connection))
''',
        "operations": "[migrations.RunPython(forwards, backwards)]",
    },
}
