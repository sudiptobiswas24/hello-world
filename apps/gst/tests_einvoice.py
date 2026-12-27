"""
E-invoices and e-way bills for a Maharashtra plant's invoices.

  S1  Karnataka buyer, inter-state. 1,000 kg of sacks at 125, 2% off:
      125,000.00 less 2,500.00 is 122,500.00, IGST 18% 22,050.00.
      Freight 3,000.00 (SAC 996511), IGST 540.00.
      Assessable 125,500.00, IGST 22,590.00, invoice 148,090.00.
      On the lorry: goods 122,500.00 + 22,050.00; the other 3,540.00 is
      the freight and its tax.
  S2  Maharashtra buyer: 100 kg at 150 = 15,000.00, CGST and SGST
      1,350.00 each, 17,700.00. Under the 50,000 limit.
  S3  Export at 83.456789 to the dollar: 1,000 kg at 1.37 is 1,370.00
      USD = 114,335.80 rupees; unit price 114.336. Two lines of 0.05
      USD are 4.17 each, 8.34 together, but the invoice's 0.10 USD is
      8.35: 0.01 of rounding.
  S4  A credit for 100 kg of S1's sacks: 12,500.00 less 250.00 is
      12,250.00, IGST 2,205.00, 14,455.00.
"""

import base64
import datetime
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import ChargeType, PartyTaxProfile
from apps.core.models import Address, AddressType, Company, Country, ExchangeRate
from apps.sales.models import Invoice, InvoiceLine

from .einvoice import EInvoice, build, invoice_stamp, prepare
from .ewaybill import CancelReason, EwayBill, TransportMode
from .ewaybill import prepare as prepare_eway
from .returns import gstr1
from .tests import DAY, SEPTEMBER, D, GstReturnTestCase, gstin

IRN = "a" * 64


def signed_qr(**claims):
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return ".".join([part({"alg": "RS256"}), part({"data": json.dumps(claims), "iss": "NIC"}),
                     "c2lnbmF0dXJl"])


class EInvoiceTestCase(GstReturnTestCase):
    def setUp(self):
        super().setUp()
        self.settings.einvoicing_from = datetime.date(2026, 4, 1)
        self.settings.save()
        plant = Address.objects.create(line1="Plot 12, MIDC Chakan", city="Pune",
                                       state="Maharashtra", postal_code="410501")
        Company.objects.update(address=plant)
        self.ka = self.party("KA-REG", gstin=gstin("29AABCK2222B1Z"))
        self.address(self.ka, "14 Gokul Road", "Hubballi", "Karnataka", "580030")
        self.mh = self.party("MH-REG", gstin=gstin("27AABCM1111A1Z"))
        self.address(self.mh, "3 Market Yard", "Nashik", "27", "422001")
        self.freight6 = ChargeType.objects.create(
            code="FRT6", name="Freight", revenue_account=self.revenue, hsn_code="996511")
        ExchangeRate.objects.create(currency=self.usd, rate=D("83.456789"),
                                    valid_from=datetime.date(2026, 9, 1))

    def address(self, party, line1, city, state, pin, kind=AddressType.BILLING, country=None):
        return Address.objects.create(party=party, address_type=kind, line1=line1, city=city,
                                      state=state, postal_code=pin, is_primary=True,
                                      country=country)

    def invoice(self, customer, lines, currency=None, day=DAY, post=True):
        from apps.sales.tests_base import port_for

        invoice = Invoice.objects.create(customer=customer, invoice_date=day,
                                         receivable_account=self.ar,
                                         currency=currency or self.inr, port_address=port_for(customer))
        for what, quantity, price, discount, taxes in lines:
            kind = {"charge": what} if isinstance(what, ChargeType) else {"item": what}
            line = InvoiceLine.objects.create(invoice=invoice, quantity=D(quantity),
                                              unit_price=D(price), discount_percent=D(discount),
                                              revenue_account=self.revenue, **kind)
            line.taxes.set(taxes)
        if post:
            invoice.post()
        return invoice

    def s1(self):
        return self.invoice(self.ka, [(self.sack, "1000", "125", "2", self.pair),
                                      (self.freight6, "1", "3000", "0", self.pair)])

    def export(self, lines):
        abroad = self.party("EXPORT", currency=self.usd, gst_registration="overseas",
                            fiscal_position=self.lut)
        uae = Country.objects.create(code="AE", name="United Arab Emirates")
        self.address(abroad, "Jebel Ali Free Zone", "Dubai", "", "", country=uae)
        return self.invoice(abroad, lines, currency=self.usd)

    def registered(self, invoice):
        record = prepare(invoice)
        record.record(IRN, "112610000000001", timezone.now(), signed_qr(
            Irn=IRN, DocNo=invoice.number, SellerGstin=self.settings.gstin,
            BuyerGstin=record.payload["BuyerDtls"]["Gstin"],
            TotInvVal=record.payload["ValDtls"]["TotInvVal"]))
        return record


class WhatIsRegisteredTests(EInvoiceTestCase):
    def test_an_inter_state_sale_with_a_discount_and_freight(self):
        invoice = self.s1()
        payload = build(invoice)
        self.assertEqual(payload["TranDtls"]["SupTyp"], "B2B")
        self.assertEqual(payload["DocDtls"], {"Typ": "INV", "No": invoice.number,
                                              "Dt": "10/09/2026"})
        self.assertEqual(payload["SellerDtls"], {
            "Gstin": self.settings.gstin, "LglNm": "Deccan Polysacks",
            "TrdNm": "Deccan Polysacks", "Addr1": "Plot 12, MIDC Chakan", "Loc": "Pune",
            "Pin": 410501, "Stcd": "27"})
        self.assertEqual(payload["BuyerDtls"]["Pos"], "29")
        self.assertEqual((payload["BuyerDtls"]["Stcd"], payload["BuyerDtls"]["Pin"]),
                         ("29", 580030))
        sacks, freight = payload["ItemList"]
        self.assertEqual(sacks, {
            "SlNo": "1", "PrdDesc": str(self.sack), "IsServc": "N", "HsnCd": "63053300",
            "Qty": 1000.0, "Unit": "KGS", "UnitPrice": 125.0, "TotAmt": 125000.0,
            "Discount": 2500.0, "AssAmt": 122500.0, "GstRt": 18.0, "IgstAmt": 22050.0,
            "CgstAmt": 0.0, "SgstAmt": 0.0, "CesRt": 0.0, "CesAmt": 0.0,
            "TotItemVal": 144550.0})
        self.assertEqual((freight["IsServc"], freight["AssAmt"], freight["IgstAmt"],
                          "Unit" in freight), ("Y", 3000.0, 540.0, False))
        self.assertEqual(payload["ValDtls"], {
            "AssVal": 125500.0, "CgstVal": 0.0, "SgstVal": 0.0, "IgstVal": 22590.0,
            "CesVal": 0.0, "StCesVal": 0.0, "Discount": 0.0, "OthChrg": 0.0,
            "RndOffAmt": 0.0, "TotInvVal": 148090.0})
        self.assertNotIn("ShipDtls", payload)

    def test_it_says_what_the_return_says(self):
        invoice = self.s1()
        payload = build(invoice)
        (row,) = gstr1(*SEPTEMBER)["b2b"]
        self.assertEqual(Decimal(str(payload["ValDtls"]["TotInvVal"])), row["value"])
        self.assertEqual(Decimal(str(payload["ValDtls"]["AssVal"])),
                         sum(item["taxable"] for item in row["items"]))
        self.assertEqual(Decimal(str(payload["ValDtls"]["IgstVal"])),
                         sum(item["igst"] for item in row["items"]))

    def test_inside_the_state(self):
        payload = build(self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)]))
        (item,) = payload["ItemList"]
        self.assertEqual((item["GstRt"], item["CgstAmt"], item["SgstAmt"], item["IgstAmt"]),
                         (18.0, 1350.0, 1350.0, 0.0))
        self.assertEqual(payload["ValDtls"]["TotInvVal"], 17700.0)

    def test_shipped_somewhere_other_than_billed(self):
        self.address(self.ka, "Godown 4, APMC", "Belagavi", "Karnataka", "590016",
                     kind=AddressType.SHIPPING)
        ship = build(self.s1())["ShipDtls"]
        self.assertEqual((ship["Loc"], ship["Pin"], ship["Stcd"]), ("Belagavi", 590016, "29"))

    def test_shipped_to_the_buyers_own_godown_names_the_buyer(self):
        self.address(self.ka, "Godown 4, APMC", "Belagavi", "Karnataka", "590016",
                     kind=AddressType.SHIPPING)
        ship = build(self.s1())["ShipDtls"]
        self.assertEqual((ship["Gstin"], ship["LglNm"]), (self.ka.tax_profile.gstin, "KA-REG"))

    def shipped_to(self, consignee, line1):
        """S1's invoice, its goods sent on the buyer's direction to `consignee`'s site in Karnataka."""
        site = self.address(consignee, line1, "Belagavi", "Karnataka", "590016", kind=AddressType.SHIPPING)
        invoice = self.invoice(self.ka, [(self.sack, "1000", "125", "2", self.pair)], post=False)
        invoice.shipping_address = site
        invoice.save()
        invoice.post()
        return Invoice.objects.get(pk=invoice.pk)

    def test_shipped_to_a_third_party_names_the_third_party(self):
        """O152: ShipDtls named the buyer's GSTIN and name at a third party's godown."""
        mill = self.party("KA-MILL", gstin=gstin("29AABCB3333C1Z"))
        mill.legal_name = "Belagavi Bag Mills Pvt Ltd"
        mill.save()
        invoice = self.shipped_to(mill, "Unit 9, Udyambag")
        payload = build(invoice)
        self.assertEqual((payload["BuyerDtls"]["Gstin"], payload["BuyerDtls"]["LglNm"]),
                         (self.ka.tax_profile.gstin, "KA-REG"))
        ship = payload["ShipDtls"]
        self.assertEqual((ship["Gstin"], ship["LglNm"], ship["Addr1"], ship["Pin"], ship["Stcd"]),
                         (mill.tax_profile.gstin, "Belagavi Bag Mills Pvt Ltd", "Unit 9, Udyambag", 590016, "29"))
        # What the invoice posted with, not the party as it stands later.
        mill.legal_name = "Renamed Mills"
        mill.save()
        PartyTaxProfile.objects.filter(party=mill).update(gstin="")
        ship = build(Invoice.objects.get(pk=invoice.pk))["ShipDtls"]
        self.assertEqual((ship["Gstin"], ship["LglNm"]), (mill.tax_profile.gstin, "Belagavi Bag Mills Pvt Ltd"))

    def test_shipped_to_an_unregistered_third_party_says_urp(self):
        farm = self.party("KA-FARM")
        ship = build(self.shipped_to(farm, "Survey 41, Hire Bagewadi"))["ShipDtls"]
        self.assertEqual((ship["Gstin"], ship["LglNm"]), ("URP", "KA-FARM"))

    def test_an_export_in_rupees_at_its_own_rate(self):
        payload = build(self.export([(self.sack, "1000", "1.37", "0", [self.zero])]))
        self.assertEqual(payload["TranDtls"]["SupTyp"], "EXPWOP")
        self.assertEqual((payload["BuyerDtls"]["Gstin"], payload["BuyerDtls"]["Pos"],
                          payload["BuyerDtls"]["Stcd"], payload["BuyerDtls"]["Pin"]),
                         ("URP", "96", "96", 999999))
        (item,) = payload["ItemList"]
        self.assertEqual((item["UnitPrice"], item["TotAmt"], item["AssAmt"], item["Discount"]),
                         (114.336, 114335.8, 114335.8, 0.0))
        self.assertEqual(payload["ExpDtls"], {"ForCur": "USD", "CntCode": "AE"})

    def test_an_exports_shipping_bill_goes_with_it_once_recorded(self):
        # O923: the shipping bill's number, date and port were kept on the invoice and never sent. Recorded before
        # the IRN is asked for, the payload built again carries them; with none recorded it says only what it knows.
        from apps.sales.exports import ShippingBill

        invoice = self.export([(self.sack, "1000", "1.37", "0", [self.zero])])
        self.assertEqual(build(invoice)["ExpDtls"], {"ForCur": "USD", "CntCode": "AE"})
        ShippingBill.objects.create(invoice=invoice, sb_number="4471203", sb_date=invoice.invoice_date,
                                    port_code="INNSA1")
        self.assertEqual(build(Invoice.objects.get(pk=invoice.pk))["ExpDtls"],
                         {"ForCur": "USD", "CntCode": "AE", "ShipBNo": "4471203",
                          "ShipBDt": invoice.invoice_date.strftime("%d/%m/%Y"), "Port": "INNSA1"})

    def test_a_paisa_of_rounding_between_the_lines_and_the_total(self):
        payload = build(self.export([(self.sack, "1", "0.05", "0", [self.zero]),
                                     (self.sack, "1", "0.05", "0", [self.zero])]))
        self.assertEqual([item["TotItemVal"] for item in payload["ItemList"]], [4.17, 4.17])
        self.assertEqual((payload["ValDtls"]["RndOffAmt"], payload["ValDtls"]["TotInvVal"]),
                         (0.01, 8.35))

    def test_a_credit_note_names_its_invoice(self):
        invoice = self.s1()
        note = invoice.create_credit_note(quantities={invoice.lines.order_by("id")[0]: D("100")})
        payload = build(note)
        self.assertEqual(payload["DocDtls"]["Typ"], "CRN")
        self.assertEqual(payload["RefDtls"], {"PrecDocDtls": [
            {"InvNo": invoice.number, "InvDt": "10/09/2026"}]})
        (item,) = payload["ItemList"]
        self.assertEqual((item["TotAmt"], item["Discount"], item["AssAmt"], item["IgstAmt"]),
                         (12500.0, 250.0, 12250.0, 2205.0))
        self.assertEqual(payload["ValDtls"]["TotInvVal"], 14455.0)


class WhatIsNotRegisteredTests(EInvoiceTestCase):
    def test_before_e_invoicing_began(self):
        self.settings.einvoicing_from = datetime.date(2026, 10, 1)
        self.settings.save()
        with self.assertRaisesMessage(ValidationError, "before e-invoicing began"):
            build(self.s1())

    def test_an_unregistered_buyer(self):
        retail = self.party("KA-UNREG", gst_state="29", gst_registration="unregistered")
        with self.assertRaisesMessage(ValidationError, "unregistered buyer"):
            build(self.invoice(retail, [(self.sack, "1", "100", "0", self.pair)]))

    def test_a_draft(self):
        draft = self.invoice(self.ka, [(self.sack, "1", "100", "0", self.pair)], post=False)
        with self.assertRaisesMessage(ValidationError, "not posted"):
            build(draft)

    def test_four_digits_of_hsn(self):
        with self.assertRaisesMessage(ValidationError, "HSN 9965"):
            build(self.invoice(self.ka, [(self.sack, "1", "100", "0", self.pair),
                                         (self.freight, "1", "50", "0", self.pair)]))

    def test_a_quantity_finer_than_the_portal_takes(self):
        with self.assertRaisesMessage(ValidationError, "three decimals"):
            build(self.invoice(self.ka, [(self.sack, "10.1235", "100", "0", self.pair)]))

    def test_a_buyer_with_no_address(self):
        bare = self.party("KA-BARE", gstin=gstin("29AABCB3333B1Z"))
        with self.assertRaisesMessage(ValidationError, "no address"):
            build(self.invoice(bare, [(self.sack, "1", "100", "0", self.pair)]))

    def test_an_address_in_another_state_than_the_registration(self):
        Address.objects.filter(party=self.ka).update(state="Goa")
        with self.assertRaisesMessage(ValidationError, "is in Goa"):
            build(self.s1())

    def test_a_name_too_long_is_refused_not_cut(self):
        Address.objects.filter(party=self.ka).update(line1="Gokul Road " * 10)
        with self.assertRaisesMessage(ValidationError, "the portal takes 1 to 100"):
            build(self.s1())

    def test_a_plant_with_no_pin(self):
        Address.objects.filter(party__isnull=True).update(postal_code="")
        with self.assertRaisesMessage(ValidationError, "six-digit PIN"):
            build(self.s1())


class WhatThePortalAnsweredTests(EInvoiceTestCase):
    @override_settings(TIME_ZONE="Asia/Kolkata")
    def test_an_answer_just_after_midnight_at_the_plant_is_on_the_invoices_day(self):
        # 00:30 in Kolkata on the invoice's day is still the day before in UTC; the plant's day decides.
        invoice = self.s1()
        just_after_midnight = datetime.datetime.combine(
            invoice.invoice_date, datetime.time(0, 30), tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        record = prepare(invoice)
        record.record(IRN, "112610000000001", just_after_midnight.astimezone(datetime.timezone.utc), signed_qr(
            Irn=IRN, DocNo=invoice.number, SellerGstin=self.settings.gstin,
            BuyerGstin=record.payload["BuyerDtls"]["Gstin"], TotInvVal=record.payload["ValDtls"]["TotInvVal"]))
        self.assertEqual(EInvoice.objects.get(pk=record.pk).irn, IRN)

    def test_kept_once_it_is_shown_to_be_this_invoices(self):
        record = self.registered(self.s1())
        self.assertEqual(record.irn, IRN)
        with self.assertRaisesMessage(ValidationError, "already registered"):
            prepare(record.invoice)
        with self.assertRaisesMessage(ValidationError, "cannot be deleted"):
            record.delete()
        record.payload = {}
        with self.assertRaisesMessage(ValidationError, "does not change"):
            record.save()

    def test_another_invoices_answer_is_refused(self):
        first, second = self.s1(), self.s1()
        record = prepare(second)
        answer = signed_qr(Irn=IRN, DocNo=first.number, SellerGstin=self.settings.gstin,
                           BuyerGstin=record.payload["BuyerDtls"]["Gstin"], TotInvVal=148090)
        with self.assertRaisesMessage(ValidationError, "another document's"):
            record.record(IRN, "1", timezone.now(), answer)
        answer = signed_qr(Irn=IRN, DocNo=second.number, SellerGstin=self.settings.gstin,
                           BuyerGstin=record.payload["BuyerDtls"]["Gstin"], TotInvVal=148000)
        with self.assertRaisesMessage(ValidationError, "worth 148000"):
            record.record(IRN, "1", timezone.now(), answer)
        with self.assertRaisesMessage(ValidationError, "not a signed QR"):
            record.record(IRN, "1", timezone.now(), "not-a-token")
        with self.assertRaisesMessage(ValidationError, "64 hexadecimal"):
            record.record("xyz", "1", timezone.now(), answer)
        before = timezone.make_aware(datetime.datetime(2026, 9, 9, 18, 0))
        with self.assertRaisesMessage(ValidationError, "on or after the invoice"):
            record.record(IRN, "1", before, answer)
        record.refresh_from_db()
        self.assertEqual(record.irn, "")

    def test_prepared_again_until_answered(self):
        invoice = self.s1()
        first = prepare(invoice)
        Address.objects.filter(party=self.ka).update(city="Hubli-Dharwad")
        second = prepare(Invoice.objects.get(pk=invoice.pk))
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.payload["BuyerDtls"]["Loc"], "Hubli-Dharwad")

    def test_an_old_invoice_carries_a_warning(self):
        invoice = self.invoice(self.ka, [(self.sack, "1", "100", "0", self.pair)],
                               day=timezone.localdate() - datetime.timedelta(days=31))
        self.assertIn("31 days old", prepare(invoice).warnings()[0])


class ThePrintedInvoiceTests(EInvoiceTestCase):
    def test_not_sent_without_its_irn_and_printed_with_it(self):
        invoice = self.s1()
        self.ka.email = "buyer@example.com"
        self.ka.save()
        with self.assertRaisesMessage(ValidationError, "no IRN yet"):
            invoice.email_to_customer()
        self.registered(invoice)
        stamp = invoice_stamp(invoice)
        self.assertEqual(stamp["rows"][0], ("IRN", IRN))
        self.assertTrue(invoice.render_pdf().startswith(b"%PDF"))
        invoice.email_to_customer()
        self.assertEqual(len(mail.outbox), 1)

    def test_an_invoice_that_needs_none_is_sent_as_before(self):
        retail = self.party("KA-UNREG", gst_state="29", gst_registration="unregistered")
        invoice = self.invoice(retail, [(self.sack, "1", "100", "0", self.pair)])
        self.assertIsNone(invoice_stamp(invoice))


class InvoiceEwayBillTests(EInvoiceTestCase):
    def test_the_goods_on_the_lorry_and_the_rest_of_the_invoice(self):
        bill = prepare_eway(self.s1(), vehicle_number="ka 25-ab 1234", distance_km=560)
        payload = bill.payload
        self.assertEqual((payload["subSupplyType"], payload["docType"], payload["toGstin"],
                          payload["toStateCode"], payload["actToStateCode"],
                          payload["transactionType"]),
                         ("1", "INV", self.ka.tax_profile.gstin, 29, 29, 1))
        (item,) = payload["itemList"]
        self.assertEqual((item["hsnCode"], item["quantity"], item["taxableAmount"],
                          item["igstRate"]), (63053300, 1000.0, 122500.0, 18.0))
        self.assertEqual((payload["totalValue"], payload["igstValue"], payload["otherValue"],
                          payload["totInvValue"]), (122500.0, 22050.0, 3540.0, 148090.0))
        self.assertEqual((payload["vehicleNo"], payload["transDistance"], payload["transMode"]),
                         ("KA25AB1234", "560", "1"))
        self.assertTrue(bill.required)

    def test_under_the_limit_it_is_built_and_says_so(self):
        bill = prepare_eway(self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)]),
                            vehicle_number="MH15CD4321")
        self.assertFalse(bill.required)
        self.assertIn("not above the limit of 50000", bill.required_because)
        self.assertEqual((bill.payload["cgstValue"], bill.payload["totInvValue"]),
                         (1350.0, 17700.0))

    def test_bill_to_one_place_ship_to_another(self):
        self.address(self.ka, "Godown 4, APMC", "Belagavi", "Karnataka", "590016",
                     kind=AddressType.SHIPPING)
        invoice = self.s1()
        bill = prepare_eway(invoice, vehicle_number="KA25AB1234")
        self.assertEqual((bill.payload["transactionType"], bill.payload["toPincode"]),
                         (2, 590016))

    def test_an_export_goes_to_the_port(self):
        """The port it named as it posted (O545): this test once wrote one onto the posted invoice by SQL."""
        invoice = self.export([(self.sack, "1000", "1.37", "0", [self.zero])])
        payload = prepare_eway(Invoice.objects.get(pk=invoice.pk),
                               vehicle_number="MH46AB1234").payload
        self.assertEqual((payload["subSupplyType"], payload["toGstin"], payload["toStateCode"],
                          payload["actToStateCode"], payload["toPincode"],
                          payload["totInvValue"]),
                         ("3", "URP", 99, 27, 400707, 114335.8))

    def test_how_it_goes_must_be_said(self):
        invoice = self.s1()
        with self.assertRaisesMessage(ValidationError, "give the vehicle number"):
            prepare_eway(invoice)
        with self.assertRaisesMessage(ValidationError, "not the shape of a vehicle"):
            prepare_eway(invoice, vehicle_number="KA-1")
        with self.assertRaisesMessage(ValidationError, "transport document"):
            prepare_eway(invoice, mode=TransportMode.RAIL)
        with self.assertRaisesMessage(ValidationError, "0 to 4000"):
            prepare_eway(invoice, vehicle_number="KA25AB1234", distance_km=4001)
        bill = prepare_eway(invoice, transporter_id="29AABCT1234F1ZX",
                            transporter_name="Sri Balaji Roadways")
        self.assertEqual((bill.payload["vehicleNo"], bill.payload["transporterId"]),
                         ("", "29AABCT1234F1ZX"))
        for shape in ("22BH1234AB", "TR09AB1234"):
            self.assertEqual(prepare_eway(invoice, vehicle_number=shape).vehicle_number, shape)

    def test_a_number_the_portal_cannot_take(self):
        invoice = self.s1()
        Invoice.objects.filter(pk=invoice.pk).update(number="INV-2026-000000001")
        with self.assertRaisesMessage(ValidationError, "up to 16 letters"):
            prepare_eway(Invoice.objects.get(pk=invoice.pk), vehicle_number="KA25AB1234")

    def test_what_moves_no_goods_or_comes_back(self):
        invoice = self.s1()
        with self.assertRaisesMessage(ValidationError, "only services"):
            prepare_eway(self.invoice(self.ka, [(self.freight6, "1", "3000", "0", self.pair)]),
                         vehicle_number="KA25AB1234")
        note = invoice.create_credit_note()
        with self.assertRaisesMessage(ValidationError, "credit note"):
            prepare_eway(note, vehicle_number="KA25AB1234")

    def test_one_standing_until_cancelled_and_only_within_a_day(self):
        invoice = self.s1()
        bill = prepare_eway(invoice, vehicle_number="KA25AB1234")
        with self.assertRaisesMessage(ValidationError, "twelve digits"):
            bill.record("1234", timezone.now())
        generated = timezone.now()
        with self.assertRaisesMessage(ValidationError, "before " + invoice.number):
            bill.record("331000000001", timezone.make_aware(datetime.datetime(2026, 9, 9)))
        with self.assertRaisesMessage(ValidationError, "expire before"):
            bill.record("331000000001", generated, generated)
        bill.record("331000000001", generated, generated + datetime.timedelta(days=3))
        with self.assertRaisesMessage(ValidationError, "already moves on e-way bill"):
            prepare_eway(invoice, vehicle_number="KA25AB1234")
        with self.assertRaisesMessage(ValidationError, "more than 24 hours"):
            bill.cancel(CancelReason.DATA_ENTRY, now=generated + datetime.timedelta(hours=25))
        with self.assertRaisesMessage(ValidationError, "other reason"):
            bill.cancel(CancelReason.OTHERS)
        with self.assertRaisesMessage(ValidationError, "cancel it"):
            bill.delete()
        bill.cancel(CancelReason.DATA_ENTRY)
        bill.vehicle_number = "KA25ZZ0000"
        with self.assertRaisesMessage(ValidationError, "is generated. Cancel it"):
            bill.save()
        again = prepare_eway(invoice, vehicle_number="KA25AB9999")
        self.assertNotEqual(again.pk, bill.pk)
        self.assertEqual(EwayBill.objects.filter(invoice=invoice).count(), 2)


class EInvoiceApiTests(EInvoiceTestCase):
    def test_prepared_answered_and_moved(self):
        invoice = self.s1()
        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("gst"))
        response = client.post("/api/gst/e-invoices/", {"invoice": invoice.pk}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        record = response.json()
        answer = signed_qr(Irn=IRN, DocNo=invoice.number, SellerGstin=self.settings.gstin,
                           BuyerGstin=record["payload"]["BuyerDtls"]["Gstin"], TotInvVal=148090)
        response = client.post(f"/api/gst/e-invoices/{record['id']}/record/", {
            "irn": IRN, "ack_number": "112610000000001", "ack_date": "2026-09-10T11:30",
            "signed_qr": answer}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(EInvoice.objects.get().irn, IRN)
        response = client.post("/api/gst/eway-bills/", {"invoice": invoice.pk,
                               "vehicle_number": "KA25AB1234"}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        bill = response.json()["id"]
        response = client.post(f"/api/gst/eway-bills/{bill}/record/", {
            "number": "331000000001", "generated_at": timezone.now().isoformat()},
            format="json")
        self.assertEqual(response.status_code, 200, response.content)
        response = client.post(f"/api/gst/eway-bills/{bill}/cancel/",
                               {"reason": "1"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        response = client.post("/api/gst/eway-bills/", {"invoice": invoice.pk}, format="json")
        self.assertEqual(response.status_code, 400)


class PlaceOfSupplyTests(EInvoiceTestCase):
    """
    Where a sale of goods is, as the owner settled it on 9 October (calc_stat/o60_place.py).
    1,000 of sacks from the Maharashtra plant, GST 18%:
    (a) to the buyer's own site, registered or not: where the goods go (IGST Act s.10(1)(a));
    (b) to someone else on the buyer's direction: the buyer's own state (s.10(1)(b)).
    The invoice's tax, GSTR-1 and the e-way bill say one place.
    """

    def setUp(self):
        super().setUp()
        self.b2c = self.party("B2C", gst_state="27", gst_registration="unregistered")
        self.address(self.b2c, "Shop 9, Main Road", "Nashik", "27", "422002")
        # Someone the buyers sell on to, in Karnataka: the goods go to them on the buyer's word.
        self.onward = self.party("KA-ONWARD", gstin=gstin("29AABCO4444D1Z"))

    def site(self, party, kind=AddressType.SHIPPING):
        return Address.objects.create(party=party, address_type=kind, line1="Plot 4, KIADB", city="Hubballi",
                                      state="29", postal_code="580001")

    def sale(self, customer, ship_to, what=None):
        invoice = Invoice.objects.create(customer=customer, invoice_date=DAY, receivable_account=self.ar,
                                         currency=self.inr, shipping_address=ship_to)
        kind = {"charge": what} if what is not None else {"item": self.sack}
        line = InvoiceLine.objects.create(invoice=invoice, quantity=D("1"), unit_price=D("1000"),
                                          revenue_account=self.revenue, **kind)
        line.taxes.set(self.pair)
        invoice.post()
        return invoice, line

    def taxes(self, line):
        return sorted((row.tax.code, row.amount) for row in line.recorded_taxes.all())

    def lorry(self, invoice):
        payload = prepare_eway(invoice, vehicle_number="MH15CD4321").payload
        return payload["toGstin"], payload["toStateCode"], payload["actToStateCode"], payload["transactionType"]

    def test_an_unregistered_buyer_at_its_own_site_across_the_state_line(self):
        """The probe: an unregistered Maharashtra buyer takes delivery at its own Karnataka site."""
        invoice, line = self.sale(self.b2c, self.site(self.b2c))
        self.assertEqual((self.taxes(line), invoice.place_of_supply), ([("IGST18", D("180.00"))], "29"))
        (row,) = gstr1(*SEPTEMBER)["b2cs"]
        self.assertEqual((row["supply"], row["place_of_supply"], row["taxable"], row["igst"], row["cgst"]),
                         ("inter", "29", D("1000.00"), D("180.00"), D("0")))
        self.assertEqual(self.lorry(invoice), ("URP", 29, 29, 2))

    def test_a_registered_buyer_at_its_own_site_across_the_state_line(self):
        invoice, line = self.sale(self.mh, self.site(self.mh))
        self.assertEqual((self.taxes(line), invoice.place_of_supply), ([("IGST18", D("180.00"))], "29"))
        (row,) = gstr1(*SEPTEMBER)["b2b"]
        self.assertEqual((row["gstin"], row["place_of_supply"], row["items"][0]["igst"]),
                         (self.mh.tax_profile.gstin, "29", D("180.00")))
        self.assertEqual(self.lorry(invoice), (self.mh.tax_profile.gstin, 29, 29, 2))
        self.assertEqual(build(invoice)["BuyerDtls"]["Pos"], "29")

    def test_a_registered_buyer_billed_and_delivered_at_its_site_across_the_state_line(self):
        # O181 (review_stat2 #8): the Karnataka site as bill-to and ship-to posts at 29;
        # the e-invoice refused it ("MH-REG is in Karnataka, but the registration is
        # in Maharashtra"). The buyer is its registration at its own address; the site
        # is where the goods went.
        site = self.site(self.mh)
        invoice = Invoice.objects.create(customer=self.mh, invoice_date=DAY, receivable_account=self.ar,
                                         currency=self.inr, shipping_address=site, billing_address=site)
        line = InvoiceLine.objects.create(invoice=invoice, item=self.sack, quantity=D("2"), unit_price=D("1000"),
                                          revenue_account=self.revenue)
        line.taxes.set(self.pair)
        invoice.post()
        self.assertEqual((self.taxes(line), invoice.place_of_supply), ([("IGST18", D("360.00"))], "29"))
        payload = build(invoice)
        buyer, ship = payload["BuyerDtls"], payload["ShipDtls"]
        self.assertEqual((buyer["Gstin"], buyer["Stcd"], buyer["Pin"], buyer["Loc"], buyer["Pos"]),
                         (self.mh.tax_profile.gstin, "27", 422001, "Nashik", "29"))
        self.assertEqual((ship["Stcd"], ship["Pin"], ship["Loc"]), ("29", 580001, "Hubballi"))

    def test_a_registered_buyer_sending_the_goods_on_to_someone_else(self):
        invoice, line = self.sale(self.mh, self.site(self.onward))
        self.assertEqual((self.taxes(line), invoice.place_of_supply),
                         ([("CGST9", D("90.00")), ("SGST9", D("90.00"))], "27"))
        (row,) = gstr1(*SEPTEMBER)["b2b"]
        self.assertEqual((row["place_of_supply"], row["items"][0]["cgst"]), ("27", D("90.00")))
        self.assertEqual(self.lorry(invoice), (self.mh.tax_profile.gstin, 27, 29, 2))

    def test_an_unregistered_buyer_sending_the_goods_on_to_someone_else(self):
        invoice, line = self.sale(self.b2c, self.site(self.onward))
        self.assertEqual((self.taxes(line), invoice.place_of_supply),
                         ([("CGST9", D("90.00")), ("SGST9", D("90.00"))], "27"))
        (row,) = gstr1(*SEPTEMBER)["b2cs"]
        self.assertEqual((row["supply"], row["place_of_supply"], row["cgst"]), ("intra", "27", D("90.00")))
        self.assertEqual(self.lorry(invoice), ("URP", 27, 29, 2))

    def test_an_address_of_no_party_is_not_placed_by_a_guess(self):
        # Refused as the goods line is saved (O162), not left to fail every read of the draft.
        nobodys = Address.objects.create(line1="Plot 4, KIADB", city="Hubballi", state="29", postal_code="580001")
        invoice = Invoice.objects.create(customer=self.b2c, invoice_date=DAY, receivable_account=self.ar,
                                         currency=self.inr, shipping_address=nobodys)
        with self.assertRaisesMessage(ValidationError, "Say whose address it is"):
            InvoiceLine.objects.create(invoice=invoice, item=self.sack, quantity=D("1"), unit_price=D("1000"),
                                       revenue_account=self.revenue)
        self.assertFalse(invoice.lines.exists())

    def test_a_draft_whose_ship_to_cannot_be_placed_still_lists_and_opens(self):
        """
        O162: one draft whose ship-to (the buyer's own) lost its state made GET
        /api/sales/invoices/ and its detail answer 400 for everyone. Reading
        never refuses now; the save and the post do.
        """
        from apps.core.management.commands import setup_roles  # noqa: F401
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        site = self.site(self.b2c)
        invoice = Invoice.objects.create(customer=self.b2c, invoice_date=DAY, receivable_account=self.ar,
                                         currency=self.inr, shipping_address=site)
        line = InvoiceLine.objects.create(invoice=invoice, item=self.sack, quantity=D("1"), unit_price=D("1000"),
                                          revenue_account=self.revenue)
        line.taxes.set(self.pair)
        Address.objects.filter(pk=site.pk).update(state="")  # edited after the draft was made
        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        self.assertEqual(client.get("/api/sales/invoices/").status_code, 200)
        self.assertEqual(client.get(f"/api/sales/invoices/{invoice.pk}/").status_code, 200)
        invoice.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "is no GST state"):
            invoice.post()
        with self.assertRaisesMessage(ValidationError, "is no GST state"):
            invoice.save()
        blank = Address.objects.create(party=self.b2c, address_type=AddressType.SHIPPING, line1="x", city="y",
                                       state="", postal_code="1")
        other = Invoice.objects.create(customer=self.b2c, invoice_date=DAY, receivable_account=self.ar,
                                       currency=self.inr, shipping_address=blank)
        with self.assertRaisesMessage(ValidationError, "is no GST state"):
            InvoiceLine.objects.create(invoice=other, item=self.sack, quantity=D("1"), unit_price=D("1000"),
                                       revenue_account=self.revenue)

    def test_a_registered_buyer_billed_and_shipped_at_one_address_across_the_state_line(self):
        """
        O161: a Maharashtra-GSTIN buyer whose one address, bill-to and ship-to,
        is in Karnataka receives the goods at its own address there: place 29,
        IGST 180 on 1,000 (s.10(1)(a)), not CGST 90 + SGST 90 at 27.
        """
        site = self.site(self.mh)
        invoice = Invoice.objects.create(customer=self.mh, invoice_date=DAY, receivable_account=self.ar,
                                         currency=self.inr, shipping_address=site, billing_address=site)
        line = InvoiceLine.objects.create(invoice=invoice, item=self.sack, quantity=D("1"), unit_price=D("1000"),
                                          revenue_account=self.revenue)
        line.taxes.set(self.pair)
        invoice.post()
        self.assertEqual((self.taxes(line), invoice.place_of_supply), ([("IGST18", D("180.00"))], "29"))

    def test_a_service_alone_is_where_the_buyer_is(self):
        invoice, line = self.sale(self.b2c, self.site(self.b2c), what=self.freight6)
        self.assertEqual((self.taxes(line), invoice.place_of_supply),
                         ([("CGST9", D("90.00")), ("SGST9", D("90.00"))], "27"))

    def test_the_order_is_taxed_where_its_invoice_will_be(self):
        from apps.sales.models import SalesOrder, SalesOrderLine

        order = SalesOrder.objects.create(customer=self.b2c, order_date=DAY, currency=self.inr,
                                          shipping_address=self.site(self.b2c))
        line = SalesOrderLine.objects.create(order=order, item=self.sack, uom=self.sack.uom, quantity=D("1"),
                                             unit_price=D("1000"), revenue_account=self.revenue)
        line.taxes.set(self.pair)
        self.assertEqual([(tax.code, amount) for tax, amount in line.tax_amounts()], [("IGST18", D("180.00"))])


class CancellingAnIrnTests(EInvoiceTestCase):
    """
    O220. S2 (17,700.00 to a Maharashtra buyer) registered now, cancelled
    within the portal's 24 hours: the request carries the IRN, a reason code
    and a remark; the portal's answer reverses the invoice by a full credit
    note on its own date, and the return and the print follow.
    """

    def s2(self):
        return self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)])

    def test_refused_outside_the_window_with_the_way_that_remains(self):
        record = self.registered(self.s2())
        with self.assertRaisesMessage(ValidationError, "more than 24 hours ago; the portal no longer cancels "
                                                       "it. Correct the invoice with a credit note instead."):
            record.cancellation("2", "Wrong rate", now=record.ack_date + datetime.timedelta(hours=24, minutes=1))

    def test_refused_while_anything_settles_the_invoice(self):
        invoice = self.s2()
        record = self.registered(invoice)
        invoice.create_credit_note(quantities={invoice.lines.get(): D("10")})
        with self.assertRaisesMessage(ValidationError, "has 1770.00 settled against it"):
            record.cancellation("2", "Wrong rate")

    def test_refused_without_a_reason_or_a_remark_and_unregistered(self):
        invoice = self.s2()
        unregistered = prepare(invoice)
        with self.assertRaisesMessage(ValidationError, "has no IRN to cancel"):
            unregistered.cancellation("2", "Wrong rate")
        record = self.registered(self.s2())
        with self.assertRaisesMessage(ValidationError, "Give a reason"):
            record.cancellation("9", "Wrong rate")
        with self.assertRaisesMessage(ValidationError, "the portal asks for a remark"):
            record.cancellation("4", "  ")
        with self.assertRaisesMessage(ValidationError, "No cancellation of"):
            record.record_cancellation(timezone.now())

    def test_within_the_window_the_request_and_the_books_after_it(self):
        invoice = self.s2()
        record = self.registered(invoice)
        self.assertEqual(record.cancellation("2", " Wrong  rate "),
                         {"Irn": IRN, "CnlRsn": "2", "CnlRem": "Wrong rate"})
        with self.assertRaisesMessage(ValidationError, "has not come"):
            record.record_cancellation(timezone.now() + datetime.timedelta(hours=2))
        note = record.record_cancellation(timezone.now())
        invoice.refresh_from_db()
        self.assertEqual((note.credits, note.invoice_date, note.total(), note.posted),
                         (invoice, invoice.invoice_date, D("17700.00"), True))
        self.assertEqual(invoice.amount_due(), D("0"))
        self.assertEqual(self.ledger(self.ar.code), D("0"))
        result = gstr1(*SEPTEMBER)
        self.assertEqual((result["b2b"], result["cdnr"]), ([], []))
        self.assertEqual([(row["kind"], row["total"], row["cancelled"]) for row in result["documents"]],
                         [("invoices", 1, 1), ("credit_notes", 1, 1)])
        stamp = invoice_stamp(invoice)
        self.assertIn(("IRN", IRN), stamp["rows"])
        self.assertEqual(stamp["rows"][1][0], "IRN cancelled")
        self.assertIsNone(stamp["qr"])
        self.assertIn("no longer a valid tax invoice", stamp["refuse_sending"])
        with self.assertRaisesMessage(ValidationError, "no longer a valid tax invoice"):
            invoice.email_to_customer(to="buyer@example.com")
        reversal = invoice_stamp(note)
        self.assertEqual(reversal["heading"], "Internal reversal: not a credit note")
        self.assertIn("is not sent to the buyer", reversal["refuse_sending"])
        self.assertEqual(stamp["heading"], "CANCELLED: not a tax invoice")
        with self.assertRaisesMessage(ValidationError, "no credit note to register"):
            build(note)
        with self.assertRaisesMessage(ValidationError, "IRN was cancelled on"):
            record.record_cancellation(timezone.now())

    def test_the_gst_officer_cancels_through_the_api(self):
        from django.contrib.auth.models import Group
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)
        officer = User.objects.create_user("officer")
        officer.groups.add(Group.objects.get(name="GST Officer"))
        client = APIClient()
        client.force_authenticate(officer)
        record = self.registered(self.s2())
        url = f"/api/gst/e-invoices/{record.pk}/"
        refused = client.post(url + "cancel/", {"reason": "7", "remarks": "x"}, format="json")
        self.assertEqual(refused.status_code, 400)
        built = client.post(url + "cancel/", {"reason": "1", "remarks": "Raised twice"}, format="json")
        self.assertEqual((built.status_code, built.json()["cancel_payload"]),
                         (200, {"Irn": IRN, "CnlRsn": "1", "CnlRem": "Raised twice"}))
        moment = timezone.now().isoformat()
        # The officer books nothing: the portal's answer is recorded by whoever posts invoices (review F8).
        self.assertEqual(client.post(url + "record_cancellation/", {"irn": IRN, "cancelled_at": moment},
                                     format="json").status_code, 403)
        receivables = User.objects.create_user("receivables")
        receivables.groups.add(Group.objects.get(name="AR Manager"))
        client.force_authenticate(receivables)
        wrong = client.post(url + "record_cancellation/", {"irn": "c" * 64, "cancelled_at": moment}, format="json")
        self.assertEqual(wrong.status_code, 400)
        done = client.post(url + "record_cancellation/", {"irn": IRN, "cancelled_at": moment}, format="json")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertIsNotNone(done.json()["cancelled_at"])
        self.assertIsNotNone(done.json()["cancellation_note"])


class DebitNoteTests(EInvoiceTestCase):
    """
    O235: the sales debit note (CGST section 34(3)). 1,000 short-billed on s1 (sacks 122,500, freight 3,000) to
    Karnataka: 976.10 + 23.90 with IGST 175.70 + 4.30, 1,180.00 (calc_fix_money/g22/o235.py).
    """

    def test_posted_printed_reported_and_registered(self):
        from apps.sales.documents import tax_invoice

        from .returns import gstr1_json

        invoice = self.s1()
        before = -self.ledger("1100")
        note = invoice.debit("1000", "Rate agreed at 126", on_date=DAY)
        self.assertEqual((note.number[:4], note.total(), -self.ledger("1100") - before),
                         ("SDN-", D("1180.00"), D("1180.00")))
        printed = tax_invoice(note)
        self.assertEqual((printed["heading"], printed["credits"]["number"]), ("Debit Note", invoice.number))
        result = gstr1(*SEPTEMBER)
        (row,) = result["cdnr"]
        self.assertEqual((row["number"], row["note_type"], row["original"], row["value"]),
                         (note.number, "D", invoice.number, D("1180.00")))
        self.assertEqual([entry["ntty"] for ctin in gstr1_json(result)["cdnr"] for entry in ctin["nt"]], ["D"])
        self.assertEqual([row["kind"] for row in result["documents"]], ["invoices", "debit_notes"])
        payload = build(note)
        self.assertEqual((payload["DocDtls"]["Typ"], payload["RefDtls"]["PrecDocDtls"][0]["InvNo"],
                          payload["ValDtls"]["TotInvVal"]), ("DBN", invoice.number, 1180.0))

    def test_its_reverse_is_a_credit_note_on_it(self):
        invoice = self.s1()
        before = -self.ledger("1100")
        note = invoice.debit("1000", "Rate agreed at 126", on_date=DAY)
        back = note.create_credit_note(on_date=DAY)
        self.assertEqual((back.total(), -self.ledger("1100") - before), (D("1180.00"), D("0.00")))
        self.assertEqual(sorted(row["note_type"] for row in gstr1(*SEPTEMBER)["cdnr"]), ["C", "D"])

    def test_refused_on_a_note_and_for_nothing(self):
        invoice = self.s1()
        with self.assertRaisesMessage(ValidationError, "more than nothing"):
            invoice.debit("0", "Rate", on_date=DAY)
        note = invoice.debit("10", "Rate", on_date=DAY)
        with self.assertRaisesMessage(ValidationError, "not against a note"):
            note.debit("10", "Rate", on_date=DAY)

    def test_through_the_api_as_the_ar_manager(self):
        from django.contrib.auth.models import Group
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ar-manager")
        user.groups.add(Group.objects.get(name="AR Manager"))
        client = APIClient()
        client.force_authenticate(user)
        invoice = self.s1()
        answer = client.post(f"/api/sales/invoices/{invoice.pk}/debit_note/",
                             {"net": "1000", "reason": "Rate agreed at 126", "date": str(DAY)}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        self.assertEqual((answer.json()["debits"], answer.json()["number"][:4]), (invoice.pk, "SDN-"))


class TaxPathsTheReviewDidNotDriveTests(EInvoiceTestCase):
    """
    O244, each path probed: S2 (17,700.00 to a Maharashtra buyer) registered now, its IRN cancellation asked
    and answered around other events. Each holds; the test says why.
    """

    def s2(self):
        return self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)])

    def test_a_payment_landing_between_the_request_and_the_answer(self):
        # Holds: the answer is asked again what settles the invoice, under its lock (_refuse_cancelling), so
        # the books never reverse an invoice money still settles; released, the answer is kept and the
        # money stands on account.
        from apps.accounting.models import Account, AccountType, Payment, PaymentDirection
        from apps.sales.models import InvoicePayment

        invoice = self.s2()
        record = self.registered(invoice)
        record.cancellation("2", "Wrong rate")
        bank = Account.objects.create(code="1010", name="Bank", account_type=AccountType.ASSET, holds_money=True)
        receipt = Payment.objects.create(party=self.mh, direction=PaymentDirection.RECEIPT, payment_date=DAY,
                                         amount=D("17700"), currency=self.inr, bank_account=bank,
                                         counterpart_account=self.ar)
        receipt.post()
        allocation = InvoicePayment.objects.create(invoice=invoice, payment=receipt, amount=D("17700"))
        with self.assertRaisesMessage(ValidationError, "has 17700.00 settled against it"):
            record.record_cancellation(timezone.now())
        record.refresh_from_db()
        self.assertIsNone(record.cancelled_at)
        allocation.delete()
        note = record.record_cancellation(timezone.now())
        self.assertEqual((note.total(), Payment.objects.get(pk=receipt.pk).posted), (D("17700.00"), True))

    def test_an_irn_cancelled_in_a_closed_period(self):
        # Holds: the reversing note is dated on the invoice's day, and a closed month refuses it in words;
        # nothing is kept half-done (the answer and the note are one transaction), so reopening September
        # and recording the answer again reverses it.
        from apps.accounting.models import AccountingPeriod

        invoice = self.s2()
        record = self.registered(invoice)
        record.cancellation("2", "Wrong rate")
        september = AccountingPeriod.objects.create(name="Sep 2026", start_date=datetime.date(2026, 9, 1),
                                                    end_date=datetime.date(2026, 9, 30))
        september.close()
        with self.assertRaises(ValidationError) as refused:
            record.record_cancellation(timezone.now())
        self.assertIn("closed", " ".join(refused.exception.messages))
        record.refresh_from_db()
        self.assertEqual((record.cancelled_at, invoice.credit_notes.count()), (None, 0))
        september.reopen()
        self.assertEqual(record.record_cancellation(timezone.now()).total(), D("17700.00"))


class PortalAnswerFromTomorrowTests(EInvoiceTestCase):
    """O289: the portal answers with when it acted; an answer from a time still to come is no answer."""

    def setUp(self):
        super().setUp()
        from django.utils import timezone

        self.later = timezone.now() + datetime.timedelta(days=5)

    def test_an_e_way_bill_generated_next_week_is_refused(self):
        from .ewaybill import prepare

        bill = prepare(self.sell(self.ka, "100000"), vehicle_number="MH12AB1234")
        with self.assertRaisesMessage(ValidationError, "has not come; the portal answers"):
            bill.record("123456789012", self.later, None)
        bill.refresh_from_db()
        self.assertEqual(bill.number, "")

    def test_an_irn_acknowledged_next_week_is_refused(self):
        from .einvoice import prepare

        invoice = self.sell(self.ka, "1000")
        record = prepare(invoice)
        with self.assertRaisesMessage(ValidationError, "has not come; the portal answers"):
            record.record(IRN, "112610000000001", self.later, signed_qr(
                Irn=IRN, DocNo=invoice.number, SellerGstin=self.settings.gstin,
                BuyerGstin=record.payload["BuyerDtls"]["Gstin"], TotInvVal=record.payload["ValDtls"]["TotInvVal"]))
        record.refresh_from_db()
        self.assertEqual(record.irn, "")


class PortalClockSkewTests(EInvoiceTestCase):
    """O289, decided: a portal's own clock may run up to five minutes ahead of the plant's, no more."""

    def generated(self, ahead):
        from unittest import mock

        from .ewaybill import prepare

        bill = prepare(self.sell(self.ka, "100000"), vehicle_number="MH12AB1234")
        now = timezone.now()
        with mock.patch("django.utils.timezone.now", return_value=now):
            bill.record("123456789012", now + ahead, None)
        return bill

    def test_four_minutes_fifty_nine_ahead_is_taken(self):
        self.assertEqual(self.generated(datetime.timedelta(minutes=4, seconds=59)).number, "123456789012")

    def test_five_minutes_one_ahead_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "has not come"):
            self.generated(datetime.timedelta(minutes=5, seconds=1))


class AFiledReturnKeepsItsFiguresTests(EInvoiceTestCase):
    """
    O386. S2 (15,000.00 + CGST 1,350.00 + SGST 1,350.00 to a Maharashtra buyer)
    is in September's GSTR-1 and GSTR-3B. Both are filed and the filings
    recorded; then the IRN is cancelled, which takes S2 off the books'
    September. The filed returns read as filed; October's, not filed, says
    September has moved and is to be reported there.
    """

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        from django.core.management import call_command

        call_command("setup_roles", verbosity=0)
        officer = User.objects.create_user("officer")
        officer.groups.add(Group.objects.get(name="GST Officer"))
        self.client_ = APIClient()
        self.client_.force_authenticate(officer)

    def read(self, name, period="2026-09"):
        response = self.client_.get(f"/api/gst/{name}/", {"period": period})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def file(self, name):
        response = self.client_.post("/api/accounting/gst-returns-filed/", {
            "return_name": name, "period": "2026-09", "filed_on": "2026-10-11", "arn": f"AA27{name}"}, format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def cancel_s2(self, record):
        record.cancellation("2", "Wrong rate")
        record.record_cancellation(timezone.now())

    def test_an_irn_is_not_cancelled_once_its_month_is_filed_and_the_return_stands(self):
        # Its reversal would be a credit note dated into the filed month (O727): refused before anything is sent.
        record = self.registered(self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)]))
        before = {name: self.read(name) for name in ("gstr1", "gstr3b")}
        self.assertEqual(before["gstr3b"]["3.1a"], {"taxable": "15000.00", "igst": "0", "cgst": "1350.00",
                                                    "sgst": "1350.00", "cess": "0"})
        self.file("gstr1")
        self.file("gstr3b")
        with self.assertRaisesMessage(ValidationError, "is in GSTR-1 2026-09, filed on 11-10-2026: its IRN is not "
                                                       "cancelled"):
            self.cancel_s2(record)
        record.refresh_from_db()
        self.assertIsNone(record.cancelled_at)

        after = {name: self.read(name) for name in ("gstr1", "gstr3b")}
        for name in ("gstr1", "gstr3b"):
            filed = after[name].pop("filed")
            self.assertEqual(filed, {"filed_on": "2026-10-11", "arn": f"AA27{name}"})
            warnings = after[name].pop("warnings")
            self.assertEqual({key: value for key, value in before[name].items() if key != "warnings"}, after[name])
            self.assertTrue(any("these are its figures as kept" in warning for warning in warnings), warnings)
            self.assertFalse(any("Since it was filed the books have moved in" in warning for warning in warnings),
                             warnings)
        export = self.client_.get("/api/gst/gstr1/json/", {"period": "2026-09"}).json()
        self.assertEqual([row["inv"][0]["inum"] for row in export["b2b"]], [record.invoice.number])

    def test_a_filed_return_is_not_unfiled_nor_its_figures_changed(self):
        from apps.accounting.gst import GstReturnFiled

        self.registered(self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)]))
        self.file("gstr3b")
        filing = GstReturnFiled.objects.get()
        # The officer may not delete a filing, and the viewset takes no DELETE from anyone.
        self.assertEqual(self.client_.delete(f"/api/accounting/gst-returns-filed/{filing.pk}/").status_code, 403)
        self.assertTrue(GstReturnFiled.objects.filter(pk=filing.pk).exists())
        with self.assertRaisesMessage(ValidationError, "A filed return stays filed"):
            filing.delete()
        with self.assertRaisesMessage(ValidationError, "kept as it was"):
            filing.figures.save()
        with self.assertRaisesMessage(ValidationError, "kept as it was"):
            filing.figures.delete()

    def test_kept_figures_read_back_exactly(self):
        from .returns import gstr3b, kept, revived

        self.registered(self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)]))
        for compiled in (gstr1(*SEPTEMBER), gstr3b(*SEPTEMBER)):
            self.assertEqual(revived(json.loads(json.dumps(kept(compiled)))), compiled)

    def test_a_filing_recorded_before_figures_were_kept_reads_the_books_and_says_so(self):
        from apps.accounting.gst import GstReturnFiled

        from .models import FiledReturnFigures

        self.registered(self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)]))
        self.file("gstr3b")
        FiledReturnFigures.objects.all()._raw_delete(FiledReturnFigures.objects.db)
        self.assertFalse(GstReturnFiled.objects.filter(figures__isnull=False).exists())
        result = self.read("gstr3b")
        self.assertEqual(result["3.1a"]["taxable"], "15000.00")
        self.assertTrue(any("its figures were not kept (it was recorded before filed figures were kept)" in warning
                            for warning in result["warnings"]), result["warnings"])
