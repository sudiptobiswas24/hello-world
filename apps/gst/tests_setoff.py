"""
The monthly set-off (setoff.py). Figures from /home/user/work/calc_w1-gst/setoff.py.
"""

import ast
import datetime
import re
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from apps.accounting.models import JournalLine

from .returns import gstr3b, month
from .reversals import review
from .setoff import GstSetOff, interest, late_fee, utilise, working
from .tests import D, gstin
from .tests_reversals import CreditLedgerTestCase, ReviewThroughTheApiTests, on


def heads(igst, cgst, sgst, cess="0"):
    return {"igst": D(igst), "cgst": D(cgst), "sgst": D(sgst), "cess": D(cess)}


class TheOrderOfTheLawTests(SimpleTestCase):
    def test_igst_pays_igst_then_what_cgst_and_sgst_credit_cannot(self):
        found = utilise(heads("5000", "8000", "8000"), heads("7000", "3500", "2000"))
        self.assertEqual(found["used"]["igst"], heads("5000", "2000", "0"))
        self.assertEqual((found["used"]["cgst"]["cgst"], found["used"]["sgst"]["sgst"]), (D("3500"), D("2000")))
        self.assertEqual(found["cash"], heads("0", "2500", "6000"))
        self.assertEqual(found["closing"], heads("0", "0", "0"))

    def test_igst_credit_is_used_up_before_any_other_rule_88a(self):
        found = utilise(heads("5000", "8000", "8000"), heads("20000", "3500", "2000"))
        self.assertEqual(found["used"]["igst"], heads("5000", "8000", "7000"))
        self.assertEqual(found["used"]["sgst"]["sgst"], D("1000"))
        self.assertEqual(found["cash"], heads("0", "0", "0"))
        self.assertEqual(found["closing"], heads("0", "3500", "1000"))

    def test_cgst_pays_igst_before_sgst_does_and_never_sgst(self):
        found = utilise(heads("4000", "1000", "1000"), heads("0", "3000", "3000"))
        self.assertEqual((found["used"]["cgst"]["igst"], found["used"]["sgst"]["igst"]), (D("2000"), D("2000")))
        self.assertEqual(found["used"]["cgst"]["sgst"], D("0"))
        self.assertEqual(found["cash"], heads("0", "0", "0"))
        found = utilise(heads("0", "0", "5000"), heads("0", "5000", "0"))
        self.assertEqual((found["cash"]["sgst"], found["closing"]["cgst"]), (D("5000"), D("5000")))



class TheFiguresOfTheLawTests(TestCase):
    # The rate and the fees are dated rows now (gst.figures, L14), read from the database: no SimpleTestCase.
    def test_interest_and_late_fee_run_from_the_day_after_the_20th(self):
        owed, days = interest(heads("0", "2500", "6000"), "2026-10", datetime.date(2026, 11, 25))
        self.assertEqual((days, owed["cgst"], owed["sgst"]), (5, D("6.16"), D("14.79")))
        self.assertEqual(interest(heads("0", "2500", "6000"), "2026-10", datetime.date(2026, 11, 20))[1], 0)
        self.assertEqual(late_fee("2026-10", datetime.date(2026, 11, 25), False, "above"), {"cgst": 125, "sgst": 125})
        self.assertEqual(late_fee("2026-10", datetime.date(2027, 11, 25), False, "1.5")["cgst"], D("1000"))
        self.assertEqual(late_fee("2026-10", datetime.date(2027, 11, 25), True, "above")["sgst"], D("250"))


class SetOffTests(CreditLedgerTestCase):
    """October: a 100,000 sale and a 10,000 bill in 2B, 1,000 of IGST credit brought in."""

    def setUp(self):
        super().setUp()
        self.ledgers.opening_igst = D("1000")
        self.ledgers.save()
        customer = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        self.sell(customer, "100000", day=datetime.date(2026, 10, 5))
        self.show_in_2b("2026-10", self.bill_on(self.vendor, "10000", datetime.date(2026, 10, 8)))

    def test_late_the_cash_carries_interest_and_fee_and_the_entry_foots(self):
        with on(datetime.date(2026, 11, 25)):
            made = GstSetOff.make("2026-10", datetime.date(2026, 11, 25), bank_account=self.bank,
                                  cpin="26112700012345")
        figures = working_figures(made)
        self.assertEqual(figures["used"]["igst"]["cgst"], D("1000"))
        self.assertEqual(figures["cash"], heads("0", "7100.00", "8100.00"))
        self.assertEqual(figures["interest"], heads("0", "17.51", "19.97"))
        self.assertEqual(figures["late_fee"], {"cgst": D("125"), "sgst": D("125")})
        self.assertEqual(made.cash_total(), D("15487.48"))
        self.assertEqual(self.balance(self.bank), D("-15487.48"))
        self.assertEqual(self.balance(self.cgst.collected_account), D("0.00"))
        self.assertEqual(self.balance(self.ledgers.interest), D("37.48"))
        self.assertEqual(self.balance(self.ledgers.late_fee), D("250"))
        self.assertEqual(self.balance(self.ledgers.cash_ledger), D("0.00"))
        # Its reverse: voided, every account where it was, and the month may be set off again.
        with on(datetime.date(2026, 11, 26)):
            made.void()
            self.assertEqual(self.balance(self.bank), D("0.00"))
            self.assertEqual(self.balance(self.cgst.collected_account), D("-9000.00"))
            with self.assertRaisesMessage(ValidationError, "voided already"):
                GstSetOff.objects.get(pk=made.pk).void()
            again = GstSetOff.make("2026-10", datetime.date(2026, 11, 26), bank_account=self.bank,
                                   cpin="26112700012346")
        self.assertEqual(working_figures(again)["days_late"], 6)

    def test_its_challan_is_in_the_cash_ledger_and_in_6_1_and_its_void_takes_it_out(self):
        # Drive gst5: the cash ledger and the 6.1 working read only reverse-charge challans, so a month paid by its
        # set-off's challan read "No challan has been paid yet" and "paid in cash 0.00". Figures from
        # /home/user/work/calc_w1f-gst/cash_ledger_6_1.py.
        from .returns import gstr3b
        from .reverse_charge import cash_ledger, cash_ledger_accounts

        self.assertIsNone(gstr3b(*month("2026-10"))["6.1_working"]["set_off"])
        with on(datetime.date(2026, 11, 25)):
            made = GstSetOff.make("2026-10", datetime.date(2026, 11, 25), bank_account=self.bank,
                                  cpin="26112700012345")
        self.assertEqual(list(cash_ledger_accounts()), [self.ledgers.cash_ledger])
        ledger = cash_ledger(self.ledgers.cash_ledger)
        self.assertEqual({head: money["deposited"] for head, money in ledger["heads"].items()},
                         heads("0", "7242.51", "8244.97"))
        self.assertEqual((ledger["heads"]["sgst"]["set_off"], ledger["balance"], ledger["difference"]),
                         (D("8244.97"), D("0"), D("0.00")))
        paid = gstr3b(*month("2026-10"))["6.1_working"]["set_off"]
        self.assertEqual((paid["paid_through_itc"], paid["paid_in_cash"]),
                         (heads("0", "1900", "900.00"), heads("0", "7100.00", "8100.00")))
        self.assertEqual((paid["interest"]["cgst"], paid["late_fee"]["sgst"]), (D("17.51"), D("125")))
        with on(datetime.date(2026, 11, 26)):
            made.void()
        self.assertEqual(cash_ledger(self.ledgers.cash_ledger)["heads"]["cgst"]["deposited"], D("0"))
        self.assertIsNone(gstr3b(*month("2026-10"))["6.1_working"]["set_off"])

    def test_the_challan_paid_from_the_bank_is_matched_on_its_statement(self):
        # Found on the wave-1 merge: the set-off's cash left the bank by its own entry, registered with nothing, so
        # its statement line could only be posted and the bank read twice the 15,200 paid.
        from apps.accounting.models import BankStatement, BankStatementLine

        with on(datetime.date(2026, 11, 20)):
            made = GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank,
                                  cpin="26112000012345")
        november = BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 11, 1), end_date=datetime.date(2026, 11, 30),
            opening_balance=D("0"), closing_balance=D("-15200.00"))
        line = BankStatementLine.objects.create(statement=november, date=datetime.date(2026, 11, 20),
                                                amount=D("-15200.00"))
        line.match_entry(made.journal_entry)
        report = november.reconciliation()
        self.assertEqual((report["difference"], report["unresolved_lines"], self.balance(self.bank)),
                         (D("0"), [], D("-15200.00")))

    def test_on_time_there_is_neither_interest_nor_fee_and_the_next_month_opens_from_its_closing(self):
        with on(datetime.date(2026, 11, 20)):
            made = GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank,
                                  cpin="26112000012345")
        self.assertEqual(made.cash_total(), D("15200.00"))
        self.assertFalse(JournalLine.objects.filter(account=self.ledgers.interest).exists())
        with on(datetime.date(2026, 12, 20)):
            november = working("2026-11", datetime.date(2026, 12, 20))
            self.assertEqual(november["opening"], heads("0", "0.00", "0.00"))
            GstSetOff.make("2026-11", datetime.date(2026, 12, 20))  # nothing owed, nothing paid
            with self.assertRaisesMessage(ValidationError, "void it first"):
                GstSetOff.objects.get(pk=made.pk).void()

    def test_refusals(self):
        with on(datetime.date(2026, 10, 30)):
            with self.assertRaisesMessage(ValidationError, "once the month is over"):
                GstSetOff.make("2026-10", datetime.date(2026, 10, 30), bank_account=self.bank, cpin="26112000012345")
        with on(datetime.date(2026, 11, 20)):
            with self.assertRaisesMessage(ValidationError, "name the bank"):
                GstSetOff.make("2026-10", datetime.date(2026, 11, 20))
            with self.assertRaisesMessage(ValidationError, "CPIN"):
                GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="12")
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="26112000012345")
            with self.assertRaisesMessage(ValidationError, "set off already"):
                working("2026-10", datetime.date(2026, 11, 20))
            with self.assertRaisesMessage(ValidationError, "set off already"):
                working("2026-09", datetime.date(2026, 11, 20))
        with self.assertRaisesMessage(ValidationError, "kept as it was made"):
            GstSetOff.objects.get().delete()


def working_figures(made):
    from .returns import revived

    return revived(made.figures)


class SetOffThroughTheApiTests(ReviewThroughTheApiTests):
    def test_the_officer_works_it_out_the_ap_manager_pays_it_and_voids_it(self):
        customer = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        self.sell(customer, "100000", day=datetime.date(2026, 10, 5))
        officer, payer = self.as_("GST Officer"), self.as_("AP Manager")
        with on(datetime.date(2026, 11, 20)):
            seen = officer.get("/api/gst/set-offs/working/", {"period": "2026-10", "date": "2026-11-20"})
            self.assertEqual(seen.status_code, 200, seen.content)
            self.assertEqual(seen.json()["cash"]["cgst"], "9000.00")
            self.assertEqual(seen.json()["challan"]["sgst"]["tax"], "9000.00")
            refused = officer.post("/api/gst/set-offs/", {"period": "2026-10", "date": "2026-11-20"}, format="json")
            self.assertEqual(refused.status_code, 403)
            self.assertEqual(self.as_("Purchasing Clerk").get("/api/gst/set-offs/").status_code, 403)
            made = payer.post("/api/gst/set-offs/", {"period": "2026-10", "date": "2026-11-20",
                                                    "bank_account": self.bank.pk, "cpin": "26112000012345"},
                              format="json")
            self.assertEqual(made.status_code, 201, made.content)
            self.assertEqual(made.json()["cash_total"], "18000.00")
            # The officer finds the challan in the GST cash ledger (drive gst5).
            ledgers = officer.get("/api/gst/cash-payments/cash_ledger/")
            self.assertEqual(ledgers.status_code, 200, ledgers.content)
            self.assertEqual([ledger["heads"]["cgst"]["deposited"] for ledger in ledgers.json()], ["9000.00"])
            self.assertEqual(officer.get(f"/api/gst/set-offs/{made.json()['id']}/").status_code, 200)
            voided = payer.post(f"/api/gst/set-offs/{made.json()['id']}/void/", {}, format="json")
            self.assertEqual(voided.status_code, 200, voided.content)
            self.assertTrue(voided.json()["voided"])

    def test_the_ap_manager_sees_the_shortfall_in_the_working_and_pays_it(self):
        self.claimed_bill()
        with on(datetime.date(2026, 11, 15)):
            review()
        payer = self.as_("AP Manager")
        with on(datetime.date(2026, 12, 20)):
            seen = payer.get("/api/gst/set-offs/working/", {"period": "2026-11", "date": "2026-12-20"})
            self.assertEqual(seen.status_code, 200, seen.content)
            self.assertEqual((seen.json()["taken_back"]["cgst"], seen.json()["cash"]["sgst"]), ("900.00", "900.00"))
            made = payer.post("/api/gst/set-offs/", {"period": "2026-11", "date": "2026-12-20",
                                                    "bank_account": self.bank.pk, "cpin": "26122000012345"},
                              format="json")
            self.assertEqual(made.status_code, 201, made.content)
            self.assertEqual(made.json()["cash_total"], "1800.00")

    def test_the_ap_manager_sets_off_a_month_whose_output_tax_is_below_nil_and_sees_what_it_carries(self):
        customer = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        with on(datetime.date(2026, 10, 5)):
            invoice = self.sell(customer, "100000", day=datetime.date(2026, 10, 5))
        payer = self.as_("AP Manager")
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="26112000012345")
            self.file("2026-10")
        with on(datetime.date(2026, 11, 10)):
            invoice.create_credit_note(on_date=datetime.date(2026, 11, 10))
        with on(datetime.date(2026, 12, 20)):
            seen = payer.get("/api/gst/set-offs/working/", {"period": "2026-11", "date": "2026-12-20"})
            self.assertEqual(seen.status_code, 200, seen.content)
            self.assertEqual((seen.json()["liability"]["cgst"], seen.json()["carried"]["sgst"]), ("-9000.00", "-9000.00"))
            made = payer.post("/api/gst/set-offs/", {"period": "2026-11", "date": "2026-12-20"}, format="json")
            self.assertEqual(made.status_code, 201, made.content)
            self.assertEqual((made.json()["cash_total"], made.json()["figures"]["carried"]["cgst"]), ("0.00", "-9000.00"))


class NilReturnFeeTests(CreditLedgerTestCase):
    """Notifications 76/2018-CT and 19/2021-CT: a return whose tax payable is nil, credit claimed or not.
    Figures from /home/user/work/calc_w1-gst/review_fixes.py (F6)."""

    def test_credit_claimed_with_nothing_payable_is_still_a_nil_return(self):
        self.show_in_2b("2026-10", self.bill_on(self.vendor, "10000", datetime.date(2026, 10, 8)))
        with on(datetime.date(2026, 11, 30)):
            found = working("2026-10", datetime.date(2026, 11, 30))
        self.assertEqual(found["added"]["cgst"], D("900.00"))
        self.assertEqual(found["days_late"], 10)
        self.assertEqual(found["late_fee"], {"cgst": D("100"), "sgst": D("100")})


class MonthsInTheirOrderTests(CreditLedgerTestCase):
    """A month is not skipped: its credit and its output tax would fall out of the ledger carried forward."""

    def test_a_month_after_a_gap_is_refused_and_the_gap_may_be_set_off(self):
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20))  # nothing owed: carries the ledger forward
        with on(datetime.date(2027, 1, 20)):
            with self.assertRaisesMessage(ValidationError, "2026-11 is not set off"):
                working("2026-12", datetime.date(2027, 1, 20))
            with self.assertRaisesMessage(ValidationError, "2026-11 is not set off"):
                GstSetOff.make("2026-12", datetime.date(2027, 1, 20))
            # November is late now: a nil return's fee, 10 a day to 250 a head.
            late = GstSetOff.make("2026-11", datetime.date(2027, 1, 20), bank_account=self.bank, cpin="27012000012345")
            self.assertEqual(late.cash_total(), D("500"))
            GstSetOff.make("2026-12", datetime.date(2027, 1, 20))
        # The first set-off made here may be any month: it opens from the portal's balance.
        self.assertEqual(GstSetOff.objects.filter(voided_on__isnull=True).count(), 3)
        from .setoff import _month_before

        self.assertEqual((_month_before("2027-01"), _month_before("2026-12")), ("2026-12", "2026-11"))


class SetOffAgainstTheReturnFiledTests(CreditLedgerTestCase):
    """A month set off before its GSTR-3B is filed: the filing must report what the set-off paid.
    Figures from /home/user/work/calc_w1-gst/review_fixes.py (F5)."""

    def test_a_filing_that_moved_from_the_set_off_is_refused_until_the_set_off_is_made_again(self):
        from apps.accounting.gst import GstReturnFiled

        customer = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        self.sell(customer, "100000", day=datetime.date(2026, 11, 5))
        with on(datetime.date(2026, 12, 5)):
            made = GstSetOff.make("2026-11", datetime.date(2026, 12, 5), bank_account=self.bank,
                                  cpin="26120500012345")
        self.assertEqual(working_figures(made)["liability"]["cgst"], D("9000.00"))
        # Not filed yet, so a sale dated in November may still post into it.
        self.sell(customer, "50000", day=datetime.date(2026, 11, 28))
        with on(datetime.date(2026, 12, 20)):
            self.assertIn("2026-11 is set off from other figures", " ".join(
                __import__("apps.gst.returns", fromlist=["gstr3b"]).gstr3b(*month("2026-11"))["warnings"]))
            with self.assertRaisesMessage(ValidationError, "set off from other figures"):
                self.file("2026-11")
            self.assertFalse(GstReturnFiled.objects.exists())
            # Its reverse: void the set-off, record the filing, set off again from the figures filed.
            GstSetOff.objects.get(pk=made.pk).void()
            self.file("2026-11")
            again = GstSetOff.make("2026-11", datetime.date(2026, 12, 20), bank_account=self.bank,
                                   cpin="26122000012345")
        self.assertEqual(working_figures(again)["liability"]["cgst"], D("13500.00"))
        self.assertEqual(self.balance(self.cgst.collected_account), D("0.00"))

    def test_a_filing_that_agrees_with_the_set_off_is_recorded(self):
        customer = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        self.sell(customer, "100000", day=datetime.date(2026, 11, 5))
        with on(datetime.date(2026, 12, 5)):
            GstSetOff.make("2026-11", datetime.date(2026, 12, 5), bank_account=self.bank, cpin="26120500012345")
        with on(datetime.date(2026, 12, 20)):
            self.file("2026-11")


class CreditTakenBackBeyondTheLedgerTests(CreditLedgerTestCase):
    """
    A month whose 4(C) is below nil (drive gst3): the credit review took back more than the month claims. It used
    to refuse the set-off for good, and every month after it. The portal adds the shortfall to 6.1's tax payable
    other than reverse charge (rules 37(1), 42, 43: "added to the output tax liability") and pays it as output tax.
    Figures from /home/user/work/calc_w1f-gst/setoff_negative_4c.py.
    """

    def setUp(self):
        super().setUp()
        self.claimed_bill()  # May: a 10,000 bill, 900 CGST and 900 SGST claimed in May's filed return
        with on(datetime.date(2026, 11, 15)):
            review()  # Rule 37: unpaid 180 days, reversed in November

    def test_with_no_credit_brought_the_shortfall_is_paid_in_cash(self):
        cgst_before = self.balance(self.cgst.paid_account)
        with on(datetime.date(2026, 12, 20)):
            found = working("2026-11", datetime.date(2026, 12, 20))
            self.assertEqual(found["added"], heads("0", "-900.00", "-900.00"))
            self.assertEqual(found["taken_back"], heads("0", "900.00", "900.00"))
            self.assertEqual(found["credit"], heads("0", "0", "0"))
            self.assertEqual(found["cash"], heads("0", "900.00", "900.00"))
            self.assertEqual(found["closing"], heads("0", "0", "0"))
            made = GstSetOff.make("2026-11", datetime.date(2026, 12, 20), bank_account=self.bank,
                                  cpin="26122000012345")
        self.assertEqual(made.cash_total(), D("1800.00"))
        self.assertEqual(self.balance(self.bank), D("-1800.00"))
        # Table 6.1 adds it to the tax payable other than reverse charge, and reads what the set-off paid of it.
        with on(datetime.date(2026, 12, 20)):
            six = gstr3b(*month("2026-11"))["6.1_working"]
        self.assertEqual((six["taken_back"], six["credit_may_set_off"], six["payable"]),
                         (heads("0", "900.00", "900.00"),) * 3)
        self.assertEqual((six["set_off"]["cpin"], six["set_off"]["paid_in_cash"]),
                         ("26122000012345", heads("0", "900.00", "900.00")))
        self.assertEqual(self.balance(self.ledgers.cash_ledger), D("0.00"))
        # The input account the review took 900 out of is paid back up: the entry is Dr input / Cr cash ledger.
        self.assertEqual(self.balance(self.cgst.paid_account) - cgst_before, D("900.00"))
        # December opens from what it left, and may be set off in its turn.
        with on(datetime.date(2027, 1, 20)):
            self.assertEqual(working("2026-12", datetime.date(2027, 1, 20))["opening"], heads("0", "0", "0"))
        # Its reverse: voided, the bank and the input account are where they were.
        with on(datetime.date(2026, 12, 21)):
            made.void()
        self.assertEqual((self.balance(self.bank), self.balance(self.cgst.paid_account)), (D("0.00"), cgst_before))

    def test_late_the_shortfall_carries_interest_and_the_full_fee_not_the_nil_one(self):
        with on(datetime.date(2026, 12, 24)):
            found = working("2026-11", datetime.date(2026, 12, 24))
        self.assertEqual(found["interest"], heads("0", "1.78", "1.78"))  # 900 x 18% x 4 / 365
        self.assertEqual(found["late_fee"], {"cgst": D("100"), "sgst": D("100")})  # 25 a day, not the nil 10

    def test_credit_brought_pays_it_in_the_order_of_the_law_igst_first(self):
        # Netted against each head's own credit first, it would leave 200 of IGST unused (Rule 88A says no).
        self.ledgers.opening_igst, self.ledgers.opening_cgst, self.ledgers.opening_sgst = D("1000"), D("500"), D("500")
        self.ledgers.save()
        with on(datetime.date(2026, 12, 20)):
            found = working("2026-11", datetime.date(2026, 12, 20))
        self.assertEqual(found["used"]["igst"], heads("0", "600", "400"))
        self.assertEqual((found["used"]["cgst"]["cgst"], found["used"]["sgst"]["sgst"]), (D("300"), D("500")))
        self.assertEqual(found["cash"], heads("0", "0", "0"))
        self.assertEqual(found["closing"], heads("0", "200", "0"))

    def test_a_set_off_is_refused_before_the_month_is_over_whatever_its_credit(self):
        with on(datetime.date(2026, 11, 30)):
            with self.assertRaisesMessage(ValidationError, "once the month is over"):
                GstSetOff.make("2026-11", datetime.date(2026, 11, 30), bank_account=self.bank, cpin="26113000012345")



class FiledInTheirOrderTests(CreditLedgerTestCase):
    """
    Drive gst4: GSTR-3B for October was recorded filed while September, with posted bills, had none, and nothing
    said so; September then stayed open to posting. The portal takes a month's return only once the month before's
    is filed (CGST Act s.39(10) for GSTR-3B, s.37(4) for GSTR-1), and a GSTR-3B only once its tax is paid (s.39(7)).
    """

    def test_a_month_whose_month_before_reports_documents_waits_for_it(self):
        from apps.accounting.gst import GstReturnFiled

        self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))
        with self.assertRaisesMessage(ValidationError, "GSTR-3B 2026-09 is not recorded as filed, and 1 posted "
                                                       "document(s) are reported in it"):
            self.file("2026-10")
        self.assertFalse(GstReturnFiled.objects.exists())
        self.file("2026-10", name="gstr1")  # September issued no invoice: GSTR-1 has nothing before it
        self.file("2026-09")
        self.file("2026-10")
        self.assertEqual(GstReturnFiled.objects.filter(return_name="gstr3b").count(), 2)

    def test_once_one_is_recorded_a_month_left_out_is_refused_even_with_nothing_in_it(self):
        self.file("2026-08")  # the first recorded here: July reports nothing in these books
        with self.assertRaisesMessage(ValidationError, "GSTR-3B 2026-09 is not recorded as filed, and GSTR-3B "
                                                       "2026-08 is recorded"):
            self.file("2026-10")
        self.file("2026-09")
        self.file("2026-10")

    def test_once_set_offs_are_made_here_a_filing_waits_for_its_month_s_set_off(self):
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20))  # nothing owed: carries the ledger forward
            self.file("2026-10")
        with on(datetime.date(2026, 12, 20)):
            with self.assertRaisesMessage(ValidationError, "No set-off stands for 2026-11, and 2026-10's does"):
                self.file("2026-11")
            GstSetOff.make("2026-11", datetime.date(2026, 12, 20))
            self.file("2026-11")

    def test_a_reverse_charge_posted_after_the_set_off_moves_the_return_from_it_o742(self):
        from .returns import kept
        from .setoff import moved_from_the_set_off

        nil = heads("0", "0", "0")
        GstSetOff.objects.create(period="2026-10", date=datetime.date(2026, 11, 20), figures=kept(
            {"added": nil, "liability": nil, "reverse_charge": nil}))
        figures = {"4C": nil, "3.1a": nil, "3.1b": nil, "3.1d": heads("0", "100.00", "100.00")}
        self.assertEqual(moved_from_the_set_off("2026-10", figures),
                         "2026-10 is set off from other figures than its GSTR-3B's (reverse charge CGST 0.00 then, "
                         "100.00 now; reverse charge SGST 0.00 then, 100.00 now): void the set-off and set it off "
                         "again from the return.")
        self.assertEqual(moved_from_the_set_off("2026-10", {**figures, "3.1d": nil}), "")


class OutputTaxBelowNilIsCarriedTests(CreditLedgerTestCase):
    """
    A month whose 3.1 output tax is below nil under a head: a credit note beyond the month's tax (review of gst4).
    It used to refuse the set-off for good, and with gst4 the filing too, and so every month after it. The set-off
    clears nil under that head and carries the excess against the same head's output tax of the months after (the
    portal's negative liability statement). Figures from /home/user/work/calc_w1f-gst/review/negative_output.py.
    """

    def setUp(self):
        super().setUp()
        self.intra = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        self.inter = self.party("KA-REG", gstin=gstin("29AABCK2222B1Z"), gst_registration="regular")

    def sale(self, customer, price, day):
        with on(day):
            return self.sell(customer, price, day=day)

    def comes_back(self, invoice, day):
        with on(day):
            invoice.create_credit_note(on_date=day)

    def test_gstr3b_s_6_1_works_the_carry_as_its_set_off_does_and_3_1_below_nil_is_said(self):
        # 6.1 took 3.1 as compiled: November showed tax payable of -9,000.00 CGST and SGST beside a set-off that
        # cleared nil and carried the 9,000.00. Figures from /home/user/work/calc_w1g-gst/below_nil_61.py.
        returned = self.sale(self.intra, "100000", datetime.date(2026, 10, 5))
        self.sale(self.inter, "50000", datetime.date(2026, 10, 6))
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="26112000012345")
            self.file("2026-10")
        self.comes_back(returned, datetime.date(2026, 11, 10))
        returned = self.sale(self.inter, "20000", datetime.date(2026, 11, 12))
        day = datetime.date(2026, 12, 20)
        with on(day):
            three = gstr3b(*month("2026-11"))
            asked = working("2026-11", day)
        # 3.1(a) as the documents net it; whether the portal takes it below nil is the tax adviser's to say.
        self.assertEqual(three["3.1a"], {**heads("3600.00", "-9000.00", "-9000.00"), "taxable": D("-80000.00")})
        six = three["6.1_working"]
        self.assertEqual(six["brought"], heads("0", "0", "0"))
        self.assertEqual(six["carried"], heads("0", "-9000.00", "-9000.00"))
        self.assertEqual(six["credit_may_set_off"], heads("3600.00", "0", "0"))
        self.assertEqual(six["payable"], heads("3600.00", "0", "0"))
        self.assertEqual((six["brought"], six["carried"], six["credit_may_set_off"]),
                         (asked["brought"], asked["carried"], asked["payable"]))
        self.assertIn("Below nil: 3.1(a) taxable value -80,000.00, CGST -9,000.00, SGST -9,000.00. The month's credit "
                      "notes are more than its supplies; the set-off clears nil under the head and carries the rest "
                      "against its output tax of the months after (CGST Act s.34(2)), as 6.1 shows. Whether the portal "
                      "takes the figure below nil, into its negative liability statement, or at nil is for the tax "
                      "adviser to say before this return is filed.", three["warnings"])

        with on(day):
            GstSetOff.make("2026-11", day, bank_account=self.bank, cpin="26122000012345")
            self.file("2026-11")
        self.sale(self.intra, "50000", datetime.date(2026, 12, 5))
        self.comes_back(returned, datetime.date(2026, 12, 8))
        day = datetime.date(2027, 1, 20)
        with on(day):
            six = gstr3b(*month("2026-12"))["6.1_working"]
            asked = working("2026-12", day)
        self.assertEqual(six["brought"], heads("0", "-9000.00", "-9000.00"))
        self.assertEqual(six["carried"], heads("-3600.00", "-4500.00", "-4500.00"))
        self.assertEqual((six["credit_may_set_off"], six["payable"]), (heads("0", "0", "0"), heads("0", "0", "0")))
        self.assertEqual((six["brought"], six["carried"], six["credit_may_set_off"]),
                         (asked["brought"], asked["carried"], asked["payable"]))

    def test_the_excess_is_carried_by_head_and_every_month_is_set_off_and_filed(self):
        from apps.accounting.gst import GstReturnFiled

        returned = self.sale(self.intra, "100000", datetime.date(2026, 10, 5))
        self.sale(self.inter, "50000", datetime.date(2026, 10, 6))
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="26112000012345")
            self.file("2026-10")
        self.comes_back(returned, datetime.date(2026, 11, 10))  # October's intra-state sale, in full
        returned = self.sale(self.inter, "20000", datetime.date(2026, 11, 12))
        with on(datetime.date(2026, 12, 20)):
            with self.assertRaisesMessage(ValidationError, "No set-off stands for 2026-11, and 2026-10's does"):
                self.file("2026-11")
            november = GstSetOff.make("2026-11", datetime.date(2026, 12, 20), bank_account=self.bank,
                                      cpin="26122000012345")
            self.file("2026-11")
        figures = working_figures(november)
        self.assertEqual(figures["liability"], heads("3600.00", "-9000.00", "-9000.00", "0.00"))
        self.assertEqual(figures["carried"], heads("0.00", "-9000.00", "-9000.00", "0.00"))
        self.assertEqual(november.cash_total(), D("3600.00"))
        self.assertEqual(self.balance(self.cgst.collected_account), D("9000.00"))  # a debit: the excess carried

        self.sale(self.intra, "50000", datetime.date(2026, 12, 5))
        self.comes_back(returned, datetime.date(2026, 12, 8))  # November's inter-state sale, in full
        with on(datetime.date(2027, 1, 20)):
            december = GstSetOff.make("2026-12", datetime.date(2027, 1, 20))
            self.file("2026-12")
        figures = working_figures(december)
        self.assertEqual(figures["brought"], heads("0.00", "-9000.00", "-9000.00", "0.00"))
        self.assertEqual(figures["carried"], heads("-3600.00", "-4500.00", "-4500.00", "0.00"))
        # Nothing payable and on time: no fee, and no entry, for nothing moved.
        self.assertEqual((figures["late_fee"], december.journal_entry), ({"cgst": D("0"), "sgst": D("0")}, None))
        self.assertEqual(list(GstReturnFiled.objects.order_by("period").values_list("period", flat=True)),
                         ["2026-10", "2026-11", "2026-12"])

        self.sale(self.intra, "100000", datetime.date(2027, 1, 5))
        self.sale(self.inter, "50000", datetime.date(2027, 1, 6))
        with on(datetime.date(2027, 2, 20)):
            january = GstSetOff.make("2027-01", datetime.date(2027, 2, 20), bank_account=self.bank,
                                     cpin="27022000012345")
        figures = working_figures(january)
        self.assertEqual(figures["cash"], heads("5400.00", "4500.00", "4500.00", "0"))
        self.assertEqual(figures["carried"], heads("0.00", "0.00", "0.00", "0.00"))
        self.assertEqual(january.cash_total(), D("14400.00"))
        for tax in (self.igst, self.cgst, self.sgst):
            self.assertEqual(self.balance(tax.collected_account), D("0.00"))
        # Its reverse: the void puts back what the carry paid, and the month set off again pays it the same.
        with on(datetime.date(2027, 2, 20)):
            with self.assertRaisesMessage(ValidationError, "void it first"):  # January opened from what it carried
                GstSetOff.objects.get(pk=december.pk).void()
            GstSetOff.objects.get(pk=january.pk).void()
            # A credit again: January's 9,000 owed, less the 4,500 December carried.
            self.assertEqual(self.balance(self.cgst.collected_account), D("-4500.00"))
            again = GstSetOff.make("2027-01", datetime.date(2027, 2, 20), bank_account=self.bank,
                                   cpin="27022000012346")
        self.assertEqual(again.cash_total(), D("14400.00"))
        self.assertEqual(self.balance(self.igst.collected_account), D("0.00"))


class EveryQuestionLeftToTheTaxAdviserIsOnTheirListTests(SimpleTestCase):
    """
    A question the application leaves on screen "for the tax adviser to say" is also on the list the owner takes
    to the adviser (docs/STATUTORY_REVIEW.md), named by the function that asks it. 3.1(a) below nil was asked only
    in a warning and a commit message, neither of which is read when the adviser's questions are drawn up, and it
    would first have been seen in the month credit notes first passed sales, perhaps on the return's due day.
    """

    ASKS = re.compile(r"tax adviser to (say|decide|confirm)")

    FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)

    def says(self, node):
        """The strings a function's own code holds: not its docstring, not those of a function inside it."""
        body = node.body[1:] if ast.get_docstring(node) is not None else node.body
        waiting = list(body)
        while waiting:
            part = waiting.pop()
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                yield part.value
            elif not isinstance(part, self.FUNCTIONS):
                waiting.extend(ast.iter_child_nodes(part))

    def asked(self, root):
        found = []
        for path in sorted((root / "apps").rglob("*.py")):
            if path.name.startswith("tests"):
                continue
            for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                        self.ASKS.search(text) for text in self.says(node)):
                    found.append(f"{path.stem}.{node.name}")
        return found

    def test_each_function_that_asks_the_tax_adviser_is_named_in_the_statutory_review(self):
        root = Path(settings.BASE_DIR)
        review = (root / "docs" / "STATUTORY_REVIEW.md").read_text()
        asked = self.asked(root)
        self.assertIn("returns._below_nil", asked)
        self.assertEqual([name for name in asked if name not in review], [])
