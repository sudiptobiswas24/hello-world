"""
A price clause under approval (g113, the panel's sales head, item 8's second half). A rep added a clause to an approved
order at a base of 110 against an index standing at 100, and every sack was credited from the first bill: the approval
covered a price the clause then changed (mistake 5, as a line added to an approved order once did).

The figures (calc_g113/scenarios.py): 1,000 sacks at 12.00, costing the sales fixture's 4.00, 0.11 kg of polymer a
sack, all of a move passed on. No clause: margin 66.67%. Base 110 against 100: each sack credited 1.10, 1,100.00 on the
first bill, margin 63.30%. Base 90: billed 1.10 more, margin 69.47%. Base 100: nothing moves.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from .models import ApprovalPolicy, ApprovalStatus, OrderStatus, SalesOrder, SalesOrderLine
from .price_variation import PriceIndex, PriceIndexValue, PriceVariationClause
from .tests_base import SalesTestCase
# The module, not the class: a TestCase named here would be collected and run again in this module.
from . import tests_reps as reps_fixture

ORDERED = datetime.date(2026, 3, 1)


class ClauseTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.approver = get_user_model().objects.create_user("controller")
        self.index = PriceIndex.objects.create(code="PP", name="PP raffia")
        PriceIndexValue.objects.create(index=self.index, valid_from=ORDERED - datetime.timedelta(days=10),
                                       value=Decimal("100"))
        self.order = SalesOrder.objects.create(customer=self.customer, order_date=ORDERED, currency=self.usd)
        self.line = self.add_line()

    def add_line(self, order=None):
        return SalesOrderLine.objects.create(order=order or self.order, item=self.item, uom=self.uom,
                                             quantity=Decimal("1000"), unit_price=Decimal("12"),
                                             revenue_account=self.revenue)

    def clause(self, line=None, base="110", **terms):
        return PriceVariationClause.objects.create(order_line=line or self.line, index=self.index,
                                                   base_value=Decimal(base), polymer_kg_per_unit=Decimal("0.11"),
                                                   **{key: Decimal(value) for key, value in terms.items()})

    def policy(self, **limits):
        return ApprovalPolicy.objects.create(code="STD", name="Standard", **{
            key: Decimal(value) for key, value in limits.items()})

    def reload(self):
        return SalesOrder.objects.get(pk=self.order.pk)

    def approved_and_confirmed(self):
        order = self.reload()
        order.approve(by=self.approver)
        order.confirm()
        return self.reload()


class AClauseIsApprovedWithThePriceTests(ClauseTestCase):
    def test_the_approver_reads_its_terms_and_what_its_first_bill_does(self):
        self.policy(max_discount_percent="15")
        self.clause()
        order = self.reload()
        self.assertEqual(order.approval_status(), ApprovalStatus.PENDING)
        self.assertIn("'WDG-1 - Widget' is priced on PP: base 110, 0.11 kg a unit, 100% passed on, nothing within 0%; the index "
                      "stood at 100 on 01 Mar 2026, so each unit is credited 1.1 from the first bill. A price clause is "
                      "approved with the price.", order.approval_reasons())
        with self.assertRaisesMessage(ValidationError, "needs approval"):
            order.confirm()

    def test_its_base_against_the_index_on_the_order_date(self):
        self.policy(max_discount_percent="15")
        for base, said in (("100", "so nothing moves on the first bill"),
                           ("90", "so each unit is billed 1.1 more from the first bill")):
            with self.subTest(base=base):
                PriceVariationClause.objects.all().delete()
                self.clause(base=base)
                self.assertTrue(any(said in reason for reason in self.reload().approval_reasons()))

    def test_an_index_with_no_value_by_the_order_date_cannot_be_weighed(self):
        self.policy(max_discount_percent="15")
        late = PriceIndex.objects.create(code="LDPE", name="LDPE")
        PriceIndexValue.objects.create(index=late, valid_from=ORDERED + datetime.timedelta(days=1), value=Decimal("90"))
        PriceVariationClause.objects.create(order_line=self.line, index=late, base_value=Decimal("100"),
                                            polymer_kg_per_unit=Decimal("0.05"))
        self.assertTrue(any("LDPE had no value on or before 01 Mar 2026, so its base cannot be weighed against it"
                            in reason for reason in self.reload().approval_reasons()))
        self.assertEqual(self.line.first_bill_move(), Decimal("0"))

    def test_no_policy_asks_nothing(self):
        self.clause()
        order = self.reload()
        self.assertEqual(order.approval_reasons(), [])
        order.confirm()
        self.assertEqual(self.reload().status, OrderStatus.CONFIRMED)


class TheMarginIsAfterTheFirstBillTests(ClauseTestCase):
    def test_a_base_above_the_index_takes_the_margin_down(self):
        self.assertEqual(self.reload().margin_percent(), Decimal("66.67"))
        clause = self.clause()
        self.assertEqual(self.line.first_bill_move(), Decimal("-1100.00"))
        self.assertEqual(self.reload().margin_percent(), Decimal("63.30"))
        clause.base_value = Decimal("90")
        clause.save()
        self.assertEqual(self.line.first_bill_move(), Decimal("1100.00"))
        self.assertEqual(self.reload().margin_percent(), Decimal("69.47"))

    def test_the_floor_is_asked_of_the_price_after_it(self):
        self.policy(min_margin_percent="65")
        self.assertFalse(any("margin" in reason for reason in self.reload().approval_reasons()))
        self.clause()
        self.assertTrue(any("below the 65.00% floor" in reason for reason in self.reload().approval_reasons()))

    def test_half_passed_on_or_inside_the_threshold(self):
        self.clause(pass_through_percent="50")
        self.assertEqual(self.line.first_bill_move(), Decimal("-550.00"))
        clause = PriceVariationClause.objects.get()
        clause.pass_through_percent, clause.threshold_percent = Decimal("100"), Decimal("10")
        clause.save()
        self.assertEqual(self.line.first_bill_move(), Decimal("0"))


class AnApprovedDraftIsLookedAtAgainTests(ClauseTestCase):
    def setUp(self):
        super().setUp()
        self.policy(max_discount_percent="15")

    def approve(self):
        order = self.reload()
        order.approve(by=self.approver)
        self.assertIsNotNone(self.reload().approved_at)

    def test_a_clause_added_changed_or_taken_off_withdraws_the_approval(self):
        clause = self.clause()
        self.approve()
        clause.base_value = Decimal("111")
        clause.save()
        self.assertIsNone(self.reload().approved_at)
        self.approve()
        clause.delete()
        self.assertIsNone(self.reload().approved_at)
        # The order, now asking nothing, is approved for a line alone: a clause added afterwards is looked at again.
        ApprovalPolicy.objects.update(max_order_value=Decimal("1"))
        self.approve()
        self.clause()
        self.assertIsNone(self.reload().approved_at)


class AConfirmedOrderKeepsItsClauseTests(ClauseTestCase):
    def setUp(self):
        super().setUp()
        self.policy(max_discount_percent="15")
        self.kept = self.clause()
        self.order = self.approved_and_confirmed()

    def assertKept(self):
        clause = PriceVariationClause.objects.get(pk=self.kept.pk)
        self.assertEqual((clause.base_value, clause.pass_through_percent, clause.threshold_percent),
                         (Decimal("110"), Decimal("100"), Decimal("0")))

    def test_saved_as_it_stands_it_stands(self):
        clause = PriceVariationClause.objects.get(pk=self.kept.pk)
        clause.save()
        self.assertKept()

    def test_changed_it_is_refused_and_left_as_approved(self):
        for field, value in (("base_value", "120"), ("pass_through_percent", "50"), ("threshold_percent", "5"),
                             ("polymer_kg_per_unit", "0.2")):
            with self.subTest(field=field):
                clause = PriceVariationClause.objects.get(pk=self.kept.pk)
                setattr(clause, field, Decimal(value))
                with self.assertRaisesMessage(ValidationError, "needs approval beyond what it has"):
                    clause.save()
                self.assertKept()

    def test_one_put_on_another_line_is_refused(self):
        order = self.reload()
        second = SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                               unit_price=Decimal("12"), revenue_account=self.revenue)
        with self.assertRaisesMessage(ValidationError, "needs approval beyond what it has"):
            self.clause(line=second, base="100")
        self.assertFalse(PriceVariationClause.objects.filter(order_line=second).exists())

    def test_taken_off_it_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "A clause cuts both ways"):
            PriceVariationClause.objects.get(pk=self.kept.pk).delete()
        self.assertKept()

    def test_with_no_policy_in_force_it_changes_as_any_line_would(self):
        ApprovalPolicy.objects.update(is_active=False)
        clause = PriceVariationClause.objects.get(pk=self.kept.pk)
        clause.base_value = Decimal("120")
        clause.save()
        clause.delete()
        self.assertFalse(PriceVariationClause.objects.exists())

    def test_a_clause_stays_on_its_line(self):
        other = self.add_line(SalesOrder.objects.create(customer=self.customer, order_date=ORDERED, currency=self.usd))
        clause = PriceVariationClause.objects.get(pk=self.kept.pk)
        clause.order_line = other
        with self.assertRaisesMessage(ValidationError, "stays on the line it was agreed for"):
            clause.save()


class ARepOverTheApiTests(reps_fixture.RepTestCase):
    def test_a_rep_changing_a_confirmed_orders_clause_is_told_why_and_nothing_changes(self):
        from rest_framework.test import APIClient

        ApprovalPolicy.objects.create(code="STD", name="Standard", max_discount_percent=Decimal("15"))
        index = PriceIndex.objects.create(code="PP", name="PP raffia")
        PriceIndexValue.objects.create(index=index, valid_from=datetime.date(2026, 8, 1), value=Decimal("100"))
        line = SalesOrderLine.objects.create(order=self.acme_order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                             unit_price=Decimal("12"), revenue_account=self.revenue)
        clause = PriceVariationClause.objects.create(order_line=line, index=index, base_value=Decimal("100"),
                                                     polymer_kg_per_unit=Decimal("0.11"))
        approver = get_user_model().objects.create_user("controller")
        order = SalesOrder.objects.get(pk=self.acme_order.pk)
        order.approve(by=approver)
        order.confirm()
        client = APIClient()
        client.force_authenticate(self.rep_a)
        answer = client.patch(f"/api/sales/price-clauses/{clause.pk}/", {"base_value": "110"}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertIn("needs approval beyond what it has", str(answer.json()))
        self.assertEqual(PriceVariationClause.objects.get(pk=clause.pk).base_value, Decimal("100"))
