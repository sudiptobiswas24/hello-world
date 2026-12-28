"""
O639, found by the mechanical half of shared rule D: a landed cost allocated kept nothing it recorded. Saved with
another amount it read that beside the entry and the stock value that landed the first, and its release then
took back what it said rather than what landed. Core's kept_as_made keeps it, and still lets its release
through; nor does the admin offer to delete one.
"""
import datetime
from decimal import Decimal

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import RequestFactory

from apps.accounting.models import Account, AccountType, ChargeType
from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .models import LandedCostApplication
from .tests_returns_and_landed import ReturnTestCase, ThirdPartyLandedCostTests


class ALandedCostIsKeptAsAllocatedTests(ReturnTestCase):
    # The freight bill's fixture (ThirdPartyLandedCostTests), without running that class's tests again here.
    goods_received = ThirdPartyLandedCostTests.goods_received
    carrier_bill = ThirdPartyLandedCostTests.carrier_bill

    def setUp(self):
        super().setUp()
        self.freight_expense = Account.objects.create(code="5300", name="Freight", account_type=AccountType.EXPENSE)
        self.freight = ChargeType.objects.create(code="FRT", name="Ocean freight", expense_account=self.freight_expense,
                                                 capitalise_into_inventory=True)
        self.carrier = Party.objects.create(code="V-CAR", name="Carrier", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.carrier, role=PartyRole.VENDOR)

    def test_its_amount_stands_and_it_is_still_released(self):
        order, receipt = self.goods_received("10", "5")
        bill, charge = self.carrier_bill("80")
        [landed] = charge.allocate_landed_cost([receipt.lines.get()], on_date=datetime.date(2026, 2, 1))
        for update_fields in (None, ["amount", "updated_at"]):
            with self.subTest(update_fields=update_fields):
                edited = LandedCostApplication.objects.get(pk=landed.pk)
                edited.amount = Decimal("1")
                with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its "
                                                               "amount"):
                    edited.save(update_fields=update_fields)
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            LandedCostApplication.objects.get(pk=landed.pk).delete()
        self.assertFalse(admin.site._registry[LandedCostApplication].has_delete_permission(
            RequestFactory().get("/"), landed))
        kept = LandedCostApplication.objects.get(pk=landed.pk)
        self.assertEqual(kept.amount, landed.amount)
        kept.release(on_date=datetime.date(2026, 2, 1))
        self.assertIsNotNone(LandedCostApplication.objects.get(pk=landed.pk).released_entry_id)
        self.assertEqual(self.balance(self.freight_expense), Decimal("80"))
