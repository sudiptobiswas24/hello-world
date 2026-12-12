"""
GST on an advance for job work.

Job work is a service, and GST on a service is due when the advance is
received, not when the work is invoiced. The advance carries its tax;
drawing it down against the final invoice gives that tax back, since the
invoice charges tax on the whole; returning it gives the tax back too.
GSTR-1 reports what was received and not invoiced in the month (table
11A) and what earlier advances were adjusted (11B); GSTR-3B nets the two
into 3.1(a). An advance for goods bears none. Refusals first; every
figure is worked in scratchpad/l1_scenarios.py.
"""

import datetime

from django.core.exceptions import ValidationError

from apps.accounting.models import Account, AccountType
from apps.core.models import Company
from apps.inventory.models import Item
from apps.sales.models import Invoice, InvoiceLine, InvoicePolicy, SalesOrder, SalesOrderLine, SuppliedItem

from .returns import gstr1, gstr1_json, gstr3b, month
from .tests import D, GstReturnTestCase, gstin

SEPTEMBER, OCTOBER = month("2026-09"), month("2026-10")
SEP, OCT = datetime.date(2026, 9, 10), datetime.date(2026, 10, 5)


class AdvanceTestCase(GstReturnTestCase):
    def setUp(self):
        super().setUp()
        self.deposits = Account.objects.create(code="2400", name="Customer advances",
                                               account_type=AccountType.LIABILITY)
        company = Company.get()
        company.customer_deposit_account = self.deposits
        company.save()
        self.settings.job_work_sac = "998821"
        self.settings.save()
        self.customer = self.party("C-JW", gstin=gstin("27AAACM1234K1Z"), gst_state="27",
                                   gst_registration="regular")
        self.conversion = Item.objects.create(sku="CONV", name="Conversion to sacks",
                                              uom=self.sack.uom, hsn_code="998821", item_type="service",
                                              track_inventory=False)
        self.granules = Item.objects.create(sku="PP", name="PP granules", uom=self.sack.uom)

    def job_work(self, quantity="1", price="10000", taxes=None, job_work=True):
        order = SalesOrder.objects.create(customer=self.customer, order_date=SEP, currency=self.inr,
                                          is_job_work=job_work, invoice_policy=InvoicePolicy.ORDERED)
        line = SalesOrderLine.objects.create(order=order, item=self.conversion, uom=self.sack.uom,
                                             quantity=D(quantity), unit_price=D(price),
                                             revenue_account=self.revenue)
        line.taxes.set(self.pair if taxes is None else taxes)
        if job_work:
            SuppliedItem.objects.create(order=order, item=self.granules)
        order.confirm()
        return order

    def advance(self, order, percent="30", day=SEP):
        deposit = order.create_down_payment_invoice(self.ar, percent=D(percent), invoice_date=day)
        deposit.post()
        return deposit

    def bill(self, order, day=OCT, quantity=None):
        if quantity is None:
            invoice = order.create_invoice(self.ar, invoice_date=day)
        else:
            from apps.sales.models import Invoice

            invoice = Invoice.objects.create(customer=self.customer, invoice_date=day, sales_order=order,
                                             receivable_account=self.ar, currency=self.inr)
            order_line = order.lines.get()
            line = InvoiceLine.objects.create(invoice=invoice, order_line=order_line, item=self.conversion,
                                              quantity=D(quantity), unit_price=order_line.unit_price,
                                              revenue_account=self.revenue)
            line.taxes.set(self.pair)
        invoice.post()
        return invoice

    def advances(self, period):
        result = gstr1(*period)
        return result["advances_received"], result["advances_adjusted"]

    def row(self, taxable, cgst, sgst):
        return {"supply": "intra", "place_of_supply": "27", "rate": D("18"), "taxable": D(taxable),
                "igst": D("0"), "cgst": D(cgst), "sgst": D(sgst), "cess": D("0")}


class RefusalTests(AdvanceTestCase):
    def test_an_advance_for_goods_bears_no_tax(self):
        order = self.job_work(job_work=False)
        deposit = order.create_down_payment_invoice(self.ar, percent=D("30"), invoice_date=SEP)
        self.assertFalse(deposit.lines.get().taxes.exists())
        deposit.lines.get().taxes.set(self.pair)
        with self.assertRaisesMessage(ValidationError, "No tax is due on an advance for goods"):
            deposit.post()

    def test_a_job_work_order_at_two_rates_takes_no_single_advance(self):
        order = SalesOrder.objects.create(customer=self.customer, order_date=SEP, currency=self.inr,
                                          is_job_work=True)
        for price, taxes in (("100", self.pair), ("50", [])):
            line = SalesOrderLine.objects.create(order=order, item=self.conversion, uom=self.sack.uom,
                                                 quantity=D("1"), unit_price=D(price),
                                                 revenue_account=self.revenue)
            line.taxes.set(taxes)
        SuppliedItem.objects.create(order=order, item=self.granules)
        order.confirm()
        with self.assertRaisesMessage(ValidationError, "different taxes"):
            order.create_down_payment_invoice(self.ar, percent=D("30"))

    def test_a_part_the_tax_cannot_reach_to_the_paisa_is_refused_naming_what_can(self):
        deposit = self.advance(self.job_work())
        with self.assertRaisesMessage(ValidationError, "give back 1180.05 or 1180.08"):
            deposit.create_credit_note(amount=D("1180.06"))
        self.assertEqual(deposit.deposit_unapplied(), D("3540.00"))


class TheAdvanceCarriesItsTaxTests(AdvanceTestCase):
    def test_received_in_september_and_invoiced_in_october(self):
        order = self.job_work()
        deposit = self.advance(order)
        line = deposit.lines.get()
        self.assertEqual((line.net_amount(), deposit.tax_total(), deposit.total()),
                         (D("3000.00"), D("540.00"), D("3540.00")))
        self.assertEqual((self.ledger("2201"), self.ledger("2202"), self.ledger("2400")),
                         (D("270.00"), D("270.00"), D("3000.00")))
        self.assertEqual(self.advances(SEPTEMBER), ([self.row("3000.00", "270.00", "270.00")], []))
        september = gstr3b(*SEPTEMBER)["3.1a"]
        self.assertEqual((september["taxable"], september["cgst"], september["sgst"]),
                         (D("3000.00"), D("270.00"), D("270.00")))

        invoice = self.bill(order)
        self.assertEqual((invoice.total(), invoice.amount_deposited(), invoice.amount_due()),
                         (D("11800.00"), D("3540.00"), D("8260.00")))
        # The advance's tax went back when it was drawn down: the invoice's alone remains.
        self.assertEqual((self.ledger("2201"), self.ledger("2202"), self.ledger("2400")),
                         (D("900.00"), D("900.00"), D("0.00")))
        self.assertEqual(self.advances(OCTOBER), ([], [self.row("3000.00", "270.00", "270.00")]))
        october = gstr3b(*OCTOBER)["3.1a"]
        self.assertEqual((october["taxable"], october["cgst"], october["sgst"]),
                         (D("7000.00"), D("630.00"), D("630.00")))
        payload = gstr1_json(gstr1(*OCTOBER))
        self.assertEqual(payload["txpd"], [{"pos": "27", "sply_ty": "INTRA", "itms": [
            {"rt": 18.0, "ad_amt": 3000.0, "iamt": 0.0, "camt": 270.0, "samt": 270.0, "csamt": 0.0}]}])
        self.assertEqual(payload["at"], [])
        self.assertNotIn("GSTR-1 table 11: advances", gstr1(*OCTOBER)["not_built"])

    def test_received_and_invoiced_in_one_month_is_in_neither_table(self):
        order = self.job_work()
        self.advance(order, day=SEP)
        self.bill(order, day=datetime.date(2026, 9, 25))
        self.assertEqual(self.advances(SEPTEMBER), ([], []))
        september = gstr3b(*SEPTEMBER)["3.1a"]
        self.assertEqual((september["taxable"], september["cgst"]), (D("10000.00"), D("900.00")))

    def test_part_given_back_and_the_rest_drawn_down_clears_the_tax_account(self):
        order = self.job_work()
        deposit = self.advance(order)
        note = deposit.create_credit_note(amount=D("1180"))
        self.assertEqual((note.lines.get().net_amount(), note.tax_total(), note.total()),
                         (D("1000.00"), D("180.00"), D("1180.00")))
        self.assertEqual(deposit.deposit_unapplied(), D("2360.00"))
        self.bill(order)
        self.assertEqual((self.ledger("2201"), self.ledger("2202"), self.ledger("2400")),
                         (D("900.00"), D("900.00"), D("0.00")))

    def test_drawn_down_in_part_then_returned_clears_to_the_paisa(self):
        # 9 x 1,234.57 = 11,111.13, tax 1,000.00 + 1,000.00; the whole taken
        # up front. Four invoiced (4,938.28 + 444.45 + 444.45) draw 5,827.18
        # down, reversing 444.45 a head. Given back by proportion alone, the
        # rest would reverse 555.56 a head where 555.55 is left: a paisa on
        # each GST account for good.
        order = self.job_work(quantity="9", price="1234.57")
        deposit = self.advance(order, percent="100")
        self.assertEqual((deposit.lines.get().net_amount(), deposit.total()), (D("11111.13"), D("13111.13")))
        invoice = self.bill(order, quantity="4")
        self.assertEqual(invoice.amount_deposited(), D("5827.18"))
        note = deposit.create_credit_note()  # the rest: 7,283.95
        self.assertEqual((note.lines.get().net_amount(), note.tax_total(), note.total()),
                         (D("6172.85"), D("1111.10"), D("7283.95")))
        self.assertEqual(deposit.deposit_unapplied(), D("0.00"))
        # Left on each GST account: the four units invoiced, and not a paisa more.
        self.assertEqual((self.ledger("2201"), self.ledger("2202"), self.ledger("2400")),
                         (D("444.45"), D("444.45"), D("0.00")))


class VouchersTests(AdvanceTestCase):
    """
    O238: a job-work advance (30% of 11,800: 3,000 and 540 GST) prints as CGST Rule 50's receipt voucher, and
    1,180 of it given back as Rule 51's refund voucher naming it.
    """

    def test_the_advance_is_a_receipt_voucher_and_its_refund_a_refund_voucher(self):
        from apps.sales.documents import render_invoice_pdf, tax_invoice

        from .tests_tax_invoice import printed_text

        deposit = self.advance(self.job_work())
        printed = tax_invoice(deposit)
        self.assertEqual((printed["heading"], printed["taxable"], [amount for _, _, amount in printed["taxes"]]),
                         ("Receipt Voucher", D("3000.00"), [D("270.00"), D("270.00")]))
        note = deposit.create_credit_note(amount=D("1180"))
        printed = tax_invoice(note)
        self.assertEqual((printed["heading"], printed["credits"]["number"], printed["taxable"]),
                         ("Refund Voucher", deposit.number, D("1000.00")))
        text = " ".join(" ".join(printed_text(render_invoice_pdf, note)).split())
        self.assertIn("Refund Voucher", text)
        self.assertIn(f"Against {deposit.number}", text)


class GivenBackInPartsTests(AdvanceTestCase):
    """
    O676: each part of an advance's tax given back takes what the parts so far carry, rounded once, less what
    they took; rounded part by part, two parts that each rounded up gave back more than the advance was charged
    and the last could not post. Worked apart from the code in calc_g90/scenarios_fix.py and boundary.py.
    """

    def unapplied(self, order, day):
        """An invoice of one sack, posted without drawing the advance, so the test says what it draws."""
        order_line = order.lines.get()
        invoice = Invoice.objects.create(customer=self.customer, invoice_date=day, sales_order=order,
                                         receivable_account=self.ar, currency=self.inr)
        line = InvoiceLine.objects.create(invoice=invoice, order_line=order_line, item=self.conversion,
                                          quantity=D("1"), unit_price=order_line.unit_price,
                                          revenue_account=self.revenue)
        line.taxes.set(self.pair)
        invoice.post(apply_deposits=False)
        return invoice

    def test_given_back_in_part_then_drawn_to_the_last_paisa(self):
        # 10 sacks of conversion at 100.39 taken whole: 1,184.60, 1,003.90 and 90.35 a head. 947.65 given back
        # is 803.09 and 72.28 a head. Two invoices of a sack, 118.47 each, reversed 9.04 a head each when each
        # was rounded on its own: 90.36 of 90.35, and the third could not post (-0.01 on its tax line). Now
        # 9.03 then 9.04, and the third draws the 0.01 left with no tax to give back.
        order = self.job_work(quantity="10", price="100.39")
        deposit = self.advance(order, percent="100", day=SEP)
        self.assertEqual((deposit.lines.get().net_amount(), deposit.tax_total(), deposit.total()),
                         (D("1003.90"), D("180.70"), D("1184.60")))
        note = deposit.create_credit_note(amount=D("947.65"), on_date=datetime.date(2026, 9, 20))
        self.assertEqual((note.lines.get().net_amount(), note.tax_total()), (D("803.09"), D("144.56")))
        drawn = []
        for day in (OCT, datetime.date(2026, 11, 5), datetime.date(2026, 12, 5)):
            application = self.bill(order, day=day, quantity="1").deposit_applications.get()
            drawn.append((application.amount, sorted(row.amount for row in application.tax_reversals.all())))
        self.assertEqual(drawn, [(D("118.47"), [D("9.03"), D("9.03")]), (D("118.47"), [D("9.04"), D("9.04")]),
                                 (D("0.01"), [])])
        # Left on each GST account: the three sacks' own tax, 9.04 each; on the advance account nothing.
        self.assertEqual((self.ledger("2201"), self.ledger("2202"), self.ledger("2400")),
                         (D("27.12"), D("27.12"), D("0.00")))
        self.assertEqual(Invoice.objects.get(pk=deposit.pk).deposit_unapplied(), D("0.00"))

    def test_a_paisa_drawn_takes_no_more_tax_than_itself(self):
        # At some points of the advance both taxes step a paisa together: 50.01 drawn first reverses 3.81 a head,
        # and a paisa drawn next would take 0.01 of each, 0.02 of tax from 0.01, and book -0.01 off the advance
        # account. Its tax stays within it: 0.01 in all, and nothing off 2400.
        order = self.job_work(quantity="10", price="100.39")
        deposit = self.advance(order, percent="100", day=SEP)
        first, second = self.unapplied(order, OCT), self.unapplied(order, OCT)
        application = first.apply_deposit(Invoice.objects.get(pk=deposit.pk), amount=D("50.01"))
        self.assertEqual(sorted(row.amount for row in application.tax_reversals.all()), [D("3.81"), D("3.81")])
        held = self.ledger("2400")
        self.assertEqual(held, D("961.51"))
        application = second.apply_deposit(Invoice.objects.get(pk=deposit.pk), amount=D("0.01"))
        self.assertEqual([row.amount for row in application.tax_reversals.all()], [D("0.01")])
        self.assertEqual(self.ledger("2400"), held)
