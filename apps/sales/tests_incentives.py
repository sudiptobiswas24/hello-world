"""
Export incentives (L37): RoDTEP and drawback booked on each shipping bill at its rate, cleared by the scrip or the
money customs credit, the scrip sold or lapsed, and every reverse path.

Every figure is worked in /home/user/work/calc_w3-trade/l37_scenarios.py. The rates are test figures, not the law:
RoDTEP on 63053300 at 1.40% of FOB capped at 2.50 a kg (2.00% from 1 October 2026), drawback at 1.50% capped at 1.40
a kg. Export 1 is 1,000 kg at USD 1.37 (FOB USD 1,370.00 at the customs rate 82.90: 1,13,573.00), its shipping bill
dated 14 September 2026; export 2 is 2,000 kg (USD 2,740.00: 2,27,146.00), dated 16 September.
"""

import datetime
from decimal import Decimal as D

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, bank_movements

from .incentives import (
    ExportIncentive, IncentiveClearing, IncentiveRate, IncentiveScrip, ScripLine, ScripUse, lapse, receive_drawback,
    sell, write_off,
)
from .sales_settings import SalesSettings
from .tests_exports import SB_DAY, ExportTestCase

SEP_16 = datetime.date(2026, 9, 16)
SEP_20 = datetime.date(2026, 9, 20)
OCT_2 = datetime.date(2026, 10, 2)
OCT_31 = datetime.date(2026, 10, 31)
SACKS = "63053300"
FABRIC = "54072000"


class IncentiveTestCase(ExportTestCase):
    def setUp(self):
        super().setUp()

        def account(code, kind, **more):
            return Account.objects.create(code=code, name=code, account_type=kind, **more)

        self.rodtep_due = account("1330", AccountType.ASSET)
        self.drawback_due = account("1331", AccountType.ASSET)
        self.scrips = account("1335", AccountType.ASSET)
        self.income = account("4950", AccountType.INCOME)
        self.scrip_loss = account("5950", AccountType.EXPENSE)
        SalesSettings.objects.update(rodtep_receivable_account=self.rodtep_due,
                                     drawback_receivable_account=self.drawback_due,
                                     export_incentive_income_account=self.income, rodtep_scrip_account=self.scrips,
                                     scrip_loss_account=self.scrip_loss)
        april = datetime.date(2026, 4, 1)
        IncentiveRate.objects.create(scheme="rodtep", tariff_code=SACKS, valid_from=april, rate_percent=D("1.40"),
                                     cap_per_unit=D("2.50"), cap_unit="kg", citation="Test figure")
        IncentiveRate.objects.create(scheme="rodtep", tariff_code=SACKS, valid_from=datetime.date(2026, 10, 1),
                                     rate_percent=D("2.00"), cap_per_unit=D("2.50"), cap_unit="kg",
                                     citation="Test figure")
        IncentiveRate.objects.create(scheme="drawback", tariff_code=SACKS, valid_from=april, rate_percent=D("1.50"),
                                     cap_per_unit=D("1.40"), cap_unit="kg", citation="Test figure")

    def shipped(self, quantity="1000", day=SB_DAY, number="1234567", invoiced=None, **more):
        """An export with its shipping bill, its FOB at the customs rate 82.90."""
        invoice = self.export(quantity=quantity, **({"day": invoiced} if invoiced else {}))
        return self.bill(invoice, number=number, day=day, fob=D(quantity) * D("1.37"), customs_rate=D("82.90"),
                         **more)

    def bill(self, invoice, number="1234567", day=SB_DAY, port="INNSA1", **more):
        from .exports import ShippingBill

        return ShippingBill.objects.create(invoice=invoice, sb_number=number, sb_date=day, port_code=port, **more)

    def book(self, bill, scheme="rodtep", quantity="1000", on=None, **more):
        return ExportIncentive.objects.create(shipping_bill=bill, scheme=scheme, quantity=D(quantity) if quantity
                                              else None, booked_on=on or bill.sb_date, **more)

    def two_exports(self):
        """Exports 1 and 2 with RoDTEP booked: 1,590 and 3,180."""
        first = self.shipped()
        second = self.shipped("2000", day=SEP_16, number="1234568")
        return self.book(first), self.book(second, quantity="2000")

    def scrip(self, *lines, day=SEP_20, number="RD2026000123", expires=OCT_31):
        scrip = IncentiveScrip.objects.create(scrip_number=number, scrip_date=day, expires_on=expires)
        for incentive, amount in lines:
            ScripLine.objects.create(scrip=scrip, incentive=incentive, amount=D(amount) if amount else None)
        return scrip


class BookedOnTheShippingBillTests(IncentiveTestCase):
    def test_rodtep_and_drawback_at_the_rate_on_the_bills_date(self):
        """A0-A2, A7: FOB 1,13,573.00; RoDTEP 1,590 (by rate); drawback 1,400 (by the cap)."""
        bill = self.shipped()
        self.assertEqual(bill.fob_inr(), D("113573.00"))
        rodtep = self.book(bill)
        drawback = self.book(bill, scheme="drawback")
        self.assertEqual((rodtep.amount, rodtep.fob_inr, rodtep.tariff_code, rodtep.rate_percent, rodtep.cap_per_unit),
                         (D("1590"), D("113573.00"), SACKS, D("1.400"), D("2.5000")))
        self.assertEqual((drawback.amount, drawback.fob_inr), (D("1400"), D("113573.00")))
        self.assertEqual(self.balance(self.rodtep_due), D("1590.00"))
        self.assertEqual(self.balance(self.drawback_due), D("1400.00"))
        self.assertEqual(self.ledger("4950"), D("2990.00"))
        self.assertEqual((rodtep.receivable_account, rodtep.income_account), (self.rodtep_due, self.income))
        self.assertEqual(rodtep.outstanding(), D("1590"))

    def test_the_rate_in_force_on_the_bills_date_is_read(self):
        """A3, G1: September's bill reads 1.40% after October's row exists; a bill of 2 October reads 2.00%."""
        september = self.book(self.shipped())
        october = self.book(self.shipped(day=OCT_2, number="1234569", invoiced=OCT_2))
        self.assertEqual((september.rate_percent, september.amount), (D("1.400"), D("1590")))
        self.assertEqual((october.rate_percent, october.amount), (D("2.000"), D("2271")))

    def test_half_a_rupee_up_and_a_bill_split_between_lines(self):
        """G2, A6: 1,05,050.00 at 1.000% is 1,050.50, booked 1,051; the 8,523.00 left at 1.40% is 119; nothing left."""
        IncentiveRate.objects.create(scheme="rodtep", tariff_code=FABRIC, valid_from=datetime.date(2026, 4, 1),
                                     rate_percent=D("1.000"), citation="Test figure")
        bill = self.shipped()
        fabric = self.book(bill, tariff_code=FABRIC, fob_inr=D("105050.00"), quantity=None)
        sacks = self.book(bill)
        self.assertEqual((fabric.amount, sacks.fob_inr, sacks.amount), (D("1051"), D("8523.00"), D("119")))
        IncentiveRate.objects.create(scheme="rodtep", tariff_code="39232990", valid_from=datetime.date(2026, 4, 1),
                                     rate_percent=D("1.000"), citation="Test figure")
        with self.assertRaisesMessage(ValidationError, "is worth 113573.00 FOB in rupees, 0.00 of it not yet claimed"):
            self.book(bill, tariff_code="39232990", quantity=None)

    def test_refused_before_anything_is_booked(self):
        """R1-R9, each on its own bill."""
        bare = self.bill(self.export())
        with self.assertRaisesMessage(ValidationError, "Type the FOB value and the customs exchange rate on SB "):
            self.book(bare)
        bill = self.shipped(number="1234570")
        with self.assertRaisesMessage(ValidationError, "No RoDTEP rate for 39232990 on 14 Sep 2026"):
            self.book(bill, tariff_code="39232990")
        IncentiveRate.objects.create(scheme="rodtep", tariff_code=FABRIC, valid_from=datetime.date(2026, 4, 1),
                                     rate_percent=D("0"), citation="Scheme ended for the line (test)")
        with self.assertRaisesMessage(ValidationError, "the line earns nothing on 14 Sep 2026"):
            self.book(bill, tariff_code=FABRIC)
        with self.assertRaisesMessage(ValidationError, "is capped at 2.5 a kg: say how many kg were shipped"):
            self.book(bill, quantity=None)
        with self.assertRaisesMessage(ValidationError, "1234570 is dated 14 Sep 2026; nothing is booked on it before"):
            self.book(bill, on=datetime.date(2026, 9, 13))
        with self.assertRaisesMessage(ValidationError, "That day has not come"):
            self.book(bill, on=timezone.localdate() + datetime.timedelta(days=2))
        with self.assertRaisesMessage(ValidationError, "113573.00 of it not yet claimed under RoDTEP"):
            self.book(bill, fob_inr=D("113573.01"))
        SalesSettings.objects.update(rodtep_receivable_account=None)
        with self.assertRaisesMessage(ValidationError, "The sales settings name no RoDTEP receivable account"):
            self.book(bill)
        SalesSettings.objects.update(rodtep_receivable_account=self.rodtep_due)
        self.book(bill)
        with self.assertRaisesMessage(ValidationError, "is booked already for 63053300"):
            self.book(bill)
        advance = self.shipped(number="1234571", filed_under="advance")
        with self.assertRaisesMessage(ValidationError, "filed under an Advance Authorisation: the All Industry Rates"):
            self.book(advance, scheme="drawback")
        self.assertEqual(ExportIncentive.objects.count(), 1)
        self.assertEqual(self.ledger("4950"), D("1590.00"))

    def test_voided_while_nothing_cleared_it_and_booked_again(self):
        """R10: the drawback voided on 20 September: income back to 1,590, the receivable nil; booked again."""
        bill = self.shipped()
        self.book(bill)
        drawback = self.book(bill, scheme="drawback")
        with self.assertRaisesMessage(ValidationError, "is booked: void it and book it again"):
            drawback.quantity = D("900")
            drawback.save()
        with self.assertRaisesMessage(ValidationError, "is booked: void it instead"):
            drawback.delete()
        with self.assertRaisesMessage(ValidationError, "Say why it is voided"):
            drawback.void(on_date=SEP_20)
        with self.assertRaisesMessage(ValidationError, "is not voided on 2026-09-13"):
            drawback.void(reason="Wrong tariff", on_date=datetime.date(2026, 9, 13))
        drawback = ExportIncentive.objects.get(pk=drawback.pk)
        drawback.void(reason="Wrong tariff", on_date=SEP_20)
        self.assertEqual((drawback.voided_on, drawback.voided_entry.date, drawback.outstanding()),
                         (SEP_20, SEP_20, D("0")))
        self.assertEqual((self.ledger("4950"), self.balance(self.drawback_due)), (D("1590.00"), D("0")))
        again = self.book(bill, scheme="drawback")
        self.assertEqual(again.amount, D("1400"))
        receive_drawback(again, D("100"), self.bank, on_date=SEP_20)
        with self.assertRaisesMessage(ValidationError, "is received or written off: reverse that first"):
            ExportIncentive.objects.get(pk=again.pk).void(reason="Again", on_date=SEP_20)

    def test_the_shipping_bill_stands_while_an_incentive_does(self):
        """R11, R12: its FOB is not retyped, nor is it marked as under an Advance Authorisation, until voided."""
        bill = self.shipped()
        drawback = self.book(bill, scheme="drawback")
        bill.fob = D("1300.00")
        with self.assertRaisesMessage(ValidationError, "stands on SB 1234567 of 14.09.2026 at INNSA1: it is not "
                                                       "changed"):
            bill.save()
        bill.refresh_from_db()
        bill.filed_under = "advance"
        with self.assertRaisesMessage(ValidationError, "it is not changed"):
            bill.save()
        drawback.void(reason="Filed under the licence", on_date=SEP_20)
        bill.save()
        self.assertEqual(bill.filed_under, "advance")
        with self.assertRaisesMessage(ValidationError, "Type the FOB value and the customs exchange rate together"):
            bill.customs_rate = None
            bill.save()


class ScripTests(IncentiveTestCase):
    def test_credited_on_a_scrip_and_the_short_credit_written_off(self):
        """B0-B3: 1,590 and 3,100 of 3,180 credited on 20 September; the 80 short written off on 25 September."""
        first, second = self.two_exports()
        self.assertEqual(second.amount, D("3180"))
        scrip = self.scrip((first, None), (second, "3100"))
        self.assertEqual(scrip.lines.get(incentive=first).amount, D("1590.00"))
        scrip.credit()
        scrip.refresh_from_db()
        self.assertEqual((scrip.status, scrip.face(), scrip.balance(), scrip.account), ("credited", D("4690.00"),
                                                                                         D("4690.00"), self.scrips))
        self.assertEqual((self.balance(self.scrips), self.balance(self.rodtep_due)), (D("4690.00"), D("80.00")))
        self.assertEqual((ExportIncentive.objects.get(pk=first.pk).outstanding(),
                          ExportIncentive.objects.get(pk=second.pk).outstanding()), (D("0"), D("80")))
        with self.assertRaisesMessage(ValidationError, "Say why it is written off"):
            write_off(second, on_date=datetime.date(2026, 9, 25))
        cleared = write_off(second, reason="Customs sanctioned 3,100", on_date=datetime.date(2026, 9, 25))
        self.assertEqual((cleared.kind, cleared.amount, cleared.account), ("written_off", D("80"), self.income))
        self.assertEqual((self.balance(self.rodtep_due), self.ledger("4950")), (D("0"), D("4690.00")))
        with self.assertRaisesMessage(ValidationError, "Nothing of"):
            write_off(second, reason="Again", on_date=datetime.date(2026, 9, 25))
        cleared.reverse(on_date=datetime.date(2026, 9, 26))
        self.assertEqual(ExportIncentive.objects.get(pk=second.pk).outstanding(), D("80"))

    def test_refused_on_a_scrip(self):
        """S1-S5."""
        first, second = self.two_exports()
        drawback = self.book(first.shipping_bill, scheme="drawback")
        scrip = self.scrip()
        with self.assertRaisesMessage(ValidationError, "is paid into the bank, not credited on a scrip"):
            ScripLine.objects.create(scrip=scrip, incentive=drawback)
        with self.assertRaisesMessage(ValidationError, "has 1590.00 outstanding not named on another scrip"):
            ScripLine.objects.create(scrip=scrip, incentive=first, amount=D("1590.01"))
        with self.assertRaisesMessage(ValidationError, "an empty scrip credits nothing"):
            scrip.credit()
        other = self.scrip((first, "1000"), number="RD2026000124")
        with self.assertRaisesMessage(ValidationError, "has 590.00 outstanding not named on another scrip"):
            ScripLine.objects.create(scrip=scrip, incentive=first, amount=D("600"))
        other.delete()
        second.void(reason="Wrong", on_date=SEP_20)
        with self.assertRaisesMessage(ValidationError, "is void"):
            ScripLine.objects.create(scrip=scrip, incentive=second)
        early = self.scrip(day=datetime.date(2026, 9, 13), number="RD2026000125")
        with self.assertRaisesMessage(ValidationError, "was booked on 14 Sep 2026, after the scrip's date"):
            ScripLine.objects.create(scrip=early, incentive=first)
        # Its date typed again once a line is on it is asked the same; what got past both is asked at credit().
        early.scrip_date = SEP_20
        early.save()
        ScripLine.objects.create(scrip=early, incentive=first, amount=D("500"))
        early.scrip_date = datetime.date(2026, 9, 13)
        with self.assertRaisesMessage(ValidationError, "was booked on 14 Sep 2026, after the scrip's date"):
            early.save()
        IncentiveScrip.objects.filter(pk=early.pk).update(scrip_date=datetime.date(2026, 9, 13))
        early.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "was booked on 14 Sep 2026, after the scrip's date"):
            early.credit()
        with self.assertRaisesMessage(ValidationError, "A scrip expires after the day it was made"):
            self.scrip(number="RD2026000126", expires=datetime.date(2026, 9, 19))

    def test_sold_reversed_sold_again_and_what_is_left_lapses(self):
        """B4, B5, B7: 2,000.00 sold for 1,960.00, reversed, sold for 1,970.00; 2,690.00 lapses on 1 November."""
        first, second = self.two_exports()
        scrip = self.scrip((first, None), (second, "3100"))
        scrip.credit()
        sale = sell(scrip, D("2000.00"), D("1960.00"), self.bank, on_date=datetime.date(2026, 9, 22))
        self.assertEqual((self.balance(self.scrips), self.balance(self.bank), self.ledger("5950")),
                         (D("2690.00"), D("1960.00"), D("-40.00")))
        with self.assertRaisesMessage(ValidationError, "has been sold or used: reverse that first"):
            IncentiveScrip.objects.get(pk=scrip.pk).void(reason="Wrong", on_date=SEP_20)
        sale.reverse(on_date=datetime.date(2026, 9, 23))
        self.assertEqual((IncentiveScrip.objects.get(pk=scrip.pk).balance(), self.ledger("5950")),
                         (D("4690.00"), D("0")))
        sell(scrip, D("2000.00"), D("1970.00"), self.bank, on_date=datetime.date(2026, 9, 23))
        self.assertEqual((IncentiveScrip.objects.get(pk=scrip.pk).balance(), self.ledger("5950")),
                         (D("2690.00"), D("-30.00")))
        with self.assertRaisesMessage(ValidationError, "has 2690.00 left"):
            sell(scrip, D("2690.01"), D("2000"), self.bank, on_date=datetime.date(2026, 9, 24))
        with self.assertRaisesMessage(ValidationError, "expired on 31 Oct 2026: what is left lapses"):
            sell(scrip, D("100"), D("98"), self.bank, on_date=datetime.date(2026, 11, 1))
        with self.assertRaisesMessage(ValidationError, "can be used until 31 Oct 2026"):
            lapse(scrip, on_date=OCT_31)
        lapsed = lapse(scrip, on_date=datetime.date(2026, 11, 1))
        self.assertEqual((lapsed.face, IncentiveScrip.objects.get(pk=scrip.pk).balance(), self.ledger("5950"),
                          self.balance(self.scrips)), (D("2690.00"), D("0"), D("-2720.00"), D("0")))
        with self.assertRaisesMessage(ValidationError, "Nothing is left on Scrip RD2026000123"):
            lapse(scrip, on_date=datetime.date(2026, 11, 2))
        with self.assertRaisesMessage(ValidationError, "is booked: reverse it"):
            lapsed.delete()

    def test_a_premium_is_credited_to_the_same_account(self):
        """B8: 2,000.00 of face for 2,010.00."""
        first, _ = self.two_exports()
        scrip = self.scrip((first, None))
        scrip.credit()
        sell(scrip, D("1590.00"), D("1600.00"), self.bank, on_date=datetime.date(2026, 9, 22))
        self.assertEqual((self.ledger("5950"), self.balance(self.bank)), (D("10.00"), D("1600.00")))

    def test_voided_while_unused_and_its_bills_outstanding_again(self):
        first, _ = self.two_exports()
        scrip = self.scrip((first, None))
        scrip.credit()
        with self.assertRaisesMessage(ValidationError, "is on scrip Scrip RD2026000123"):
            ExportIncentive.objects.get(pk=first.pk).void(reason="Wrong", on_date=SEP_20)
        IncentiveScrip.objects.get(pk=scrip.pk).void(reason="Typed against the wrong bill", on_date=SEP_20)
        self.assertEqual((ExportIncentive.objects.get(pk=first.pk).outstanding(), self.balance(self.scrips),
                          self.balance(self.rodtep_due)), (D("1590"), D("0"), D("4770.00")))
        with self.assertRaisesMessage(ValidationError, "is void: only a credited scrip is sold or used"):
            sell(scrip, D("10"), D("9"), self.bank, on_date=SEP_20)


class DrawbackReceivedTests(IncentiveTestCase):
    def test_received_written_off_and_reversed(self):
        """C1, C2: 1,350.00 into the bank on 30 September, 50.00 written off on 1 October, the receipt reversed."""
        drawback = self.book(self.shipped(), scheme="drawback")
        rodtep = self.book(drawback.shipping_bill)
        with self.assertRaisesMessage(ValidationError, "has 1400.00 outstanding"):
            receive_drawback(drawback, D("1400.01"), self.bank, on_date=datetime.date(2026, 9, 30))
        with self.assertRaisesMessage(ValidationError, "is not a bank, cash or card account"):
            receive_drawback(drawback, D("1350"), self.income, on_date=datetime.date(2026, 9, 30))
        with self.assertRaisesMessage(ValidationError, "comes as a duty credit scrip, not money"):
            receive_drawback(rodtep, D("100"), self.bank, on_date=datetime.date(2026, 9, 30))
        received = receive_drawback(drawback, D("1350.00"), self.bank, on_date=datetime.date(2026, 9, 30),
                                    reference="DBK scroll 4471")
        self.assertEqual((ExportIncentive.objects.get(pk=drawback.pk).outstanding(), self.balance(self.bank)),
                         (D("50.00"), D("1350.00")))
        write_off(drawback, reason="Short sanctioned", on_date=datetime.date(2026, 10, 1))
        self.assertEqual((ExportIncentive.objects.get(pk=drawback.pk).outstanding(),
                          self.balance(self.drawback_due)), (D("0"), D("0")))
        received.reverse(on_date=datetime.date(2026, 10, 2))
        self.assertEqual((ExportIncentive.objects.get(pk=drawback.pk).outstanding(), self.balance(self.bank)),
                         (D("1350.00"), D("0")))
        with self.assertRaisesMessage(ValidationError, "is reversed already"):
            IncentiveClearing.objects.get(pk=received.pk).reverse(on_date=datetime.date(2026, 10, 2))

    def test_what_came_into_the_bank_is_matched_to_a_statement_line(self):
        """
        Drawback received and a scrip sold move money through the bank without a Payment: each entry and its reversal
        is registered (accounting.register_bank_movements), so a statement line is matched to it rather than posted
        again; a write-off moved no money. Unregistered, the bank statements refused the match (the demo's).
        """
        drawback = self.book(self.shipped(number="1234569"), scheme="drawback")
        received = receive_drawback(drawback, D("1350.00"), self.bank, on_date=datetime.date(2026, 9, 30))
        written_off = write_off(drawback, reason="Short sanctioned", on_date=datetime.date(2026, 10, 1))
        received.reverse(on_date=datetime.date(2026, 10, 2))
        received = IncentiveClearing.objects.get(pk=received.pk)
        first, second = self.two_exports()
        scrip = self.scrip((first, None), (second, "3100"))
        scrip.credit()
        sale = sell(scrip, D("2000.00"), D("1960.00"), self.bank, on_date=datetime.date(2026, 9, 22))
        sale.reverse(on_date=datetime.date(2026, 9, 23))
        sale = ScripUse.objects.get(pk=sale.pk)
        moved = set(bank_movements(self.bank).values_list("pk", flat=True))
        self.assertEqual(moved, {received.journal_entry_id, received.reversed_entry_id, sale.journal_entry_id,
                                 sale.reversed_entry_id})
        self.assertNotIn(written_off.journal_entry_id, moved)


class IncentiveApiTests(IncentiveTestCase):
    def as_(self, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(role.lower().replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_accounts_receivable_book_clear_and_sell_and_others_may_not(self):
        bill = self.shipped()
        ar = self.as_("AR Manager")
        answer = ar.post("/api/sales/export-incentives/", {"shipping_bill": bill.pk, "scheme": "rodtep",
                                                           "quantity": "1000", "booked_on": "2026-09-14"},
                         format="json")
        self.assertEqual(answer.status_code, 201, answer.data)
        shown = answer.json()
        self.assertEqual((shown["amount"], shown["fob_inr"], shown["tariff_code"], shown["outstanding"],
                          shown["status"]),
                         ("1590.00", "113573.00", SACKS, "1590.00", "open"))
        incentive = answer.data["id"]
        scrip = ar.post("/api/sales/rodtep-scrips/", {"scrip_number": "rd2026000123", "scrip_date": "2026-09-20",
                                                      "expires_on": "2026-10-31"}, format="json")
        self.assertEqual((scrip.status_code, scrip.data["scrip_number"]), (201, "RD2026000123"))
        line = ar.post("/api/sales/scrip-lines/", {"scrip": scrip.data["id"], "incentive": incentive}, format="json")
        self.assertEqual((line.status_code, line.data["amount"]), (201, "1590.00"))
        credited = ar.post(f"/api/sales/rodtep-scrips/{scrip.data['id']}/credit/", {}, format="json")
        self.assertEqual((credited.status_code, credited.json()["balance"]), (200, "1590.00"))
        sold = ar.post("/api/sales/scrip-uses/sell/", {"scrip": scrip.data["id"], "face": "1000", "price": "980",
                                                      "bank_account": self.bank.pk, "date": "2026-09-22"},
                       format="json")
        self.assertEqual((sold.status_code, sold.json()["loss"]), (201, "20.00"))
        back = ar.post(f"/api/sales/scrip-uses/{sold.data['id']}/reverse/", {"date": "2026-09-23"}, format="json")
        self.assertEqual((back.status_code, back.data["reversed"]), (200, True))
        rep = self.as_("Sales Rep")
        self.assertEqual(rep.get("/api/sales/export-incentives/").status_code, 403)
        officer = self.as_("GST Officer")
        self.assertEqual(officer.get(f"/api/sales/export-incentives/{incentive}/").status_code, 200)
        refused = officer.post("/api/sales/export-incentives/", {"shipping_bill": bill.pk, "scheme": "drawback",
                                                                 "quantity": "1000"}, format="json")
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(ar.post("/api/sales/incentive-rates/", {}, format="json").status_code, 403)
        controller = self.as_("Controller")
        rate = controller.post("/api/sales/incentive-rates/", {
            "scheme": "drawback", "tariff_code": "5407.20.00", "valid_from": "2026-04-01", "rate_percent": "1.1",
            "citation": "Test figure"}, format="json")
        self.assertEqual((rate.status_code, rate.data["tariff_code"]), (201, FABRIC))
        read = IncentiveRate.objects.get(scheme="rodtep", valid_from=datetime.date(2026, 4, 1))
        used = controller.patch(f"/api/sales/incentive-rates/{read.pk}/", {"rate_percent": "1.5"}, format="json")
        self.assertEqual(used.status_code, 400)
        self.assertIn("was booked at this rate", str(used.data))

    def test_the_shipping_bill_carries_its_fob_over_the_api(self):
        invoice = self.export()
        ar = self.as_("AR Manager")
        answer = ar.post("/api/sales/shipping-bills/", {"invoice": invoice.pk, "sb_number": "1234567",
                                                        "sb_date": "2026-09-14", "port_code": "innsa1",
                                                        "fob": "1370.00", "customs_rate": "82.90",
                                                        "filed_under": "epcg"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.data)
        self.assertEqual((answer.json()["fob_inr"], answer.data["filed_under"], answer.data["currency_code"]),
                         ("113573.00", "epcg", "USD"))
        too_much = ar.patch(f"/api/sales/shipping-bills/{answer.data['id']}/", {"fob": "1370.01"}, format="json")
        self.assertEqual(too_much.status_code, 400)
        self.assertIn("billed 1370.00 in its currency", str(too_much.data))
        self.assertFalse(ScripUse.objects.exists())
