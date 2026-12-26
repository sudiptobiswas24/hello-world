"""
L13, CRM basics (calc_w2-sal/part2_scenarios.py, CRM): quotation templates and the wording beside a quotation's
priced lines, one lead entered twice merged and the merge undone, and planned calls and visits.

Template: a section "HDPE woven sacks", 20,000 of the widget at 9.70 = 194,000.00, a note "Rates ex-works".
Plan started on 10 December 2026: a call due the 11th, a visit the 17th, a call the 24th (no month end crossed).
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .crm import Activity, ActivityPlan, ActivityPlanStep, Lead, LeadMerge, LeadStatus, follow_ups_due
from .models import Quotation, QuotationLine, QuotationStatus
from .quotation_templates import QuotationTemplate, QuotationTemplateLine, QuotationText, quotation_rows
from .tests_base import carries_every_customer
from .tests_crm import CrmTestCase

QUOTED = datetime.date(2026, 12, 7)
STARTED = datetime.date(2026, 12, 10)


class TemplateTestCase(CrmTestCase):
    def setUp(self):
        super().setUp()
        self.template = QuotationTemplate.objects.create(name="Cement sacks, 50 kg")
        QuotationTemplateLine.objects.create(template=self.template, position=1, kind="section",
                                             text="HDPE woven sacks")
        QuotationTemplateLine.objects.create(template=self.template, position=2, kind="item", item=self.item,
                                             quantity=Decimal("20000"), unit_price=Decimal("9.70"),
                                             text="50 kg sack, 2 colour print")
        QuotationTemplateLine.objects.create(template=self.template, position=3, kind="note",
                                             text="Rates ex-works; freight extra")

    def quotation(self):
        return Quotation.objects.create(customer=self.customer, quotation_date=QUOTED, currency=self.usd)


class TemplateRefusalTests(TemplateTestCase):
    def test_a_template_is_applied_to_a_draft_only_and_only_in_use_and_with_rows(self):
        quotation = self.quotation()
        quotation.status = QuotationStatus.SENT
        quotation.save(update_fields=["status"])
        with self.assertRaisesMessage(ValidationError, "has gone to the customer; revise it"):
            self.template.apply(quotation)
        draft = self.quotation()
        self.template.is_active = False
        self.template.save()
        with self.assertRaisesMessage(ValidationError, "is no longer in use"):
            self.template.apply(draft)
        empty = QuotationTemplate.objects.create(name="Empty")
        with self.assertRaisesMessage(ValidationError, "has no rows to add"):
            empty.apply(draft)

    def test_a_row_is_an_item_with_a_quantity_or_words_without_one(self):
        with self.assertRaisesMessage(ValidationError, "names the item and how many"):
            QuotationTemplateLine.objects.create(template=self.template, kind="item", item=self.item)
        with self.assertRaisesMessage(ValidationError, "carries words, not an item"):
            QuotationTemplateLine.objects.create(template=self.template, kind="note", text="x", item=self.item)
        with self.assertRaisesMessage(ValidationError, "Say what the heading or the note reads"):
            QuotationTemplateLine.objects.create(template=self.template, kind="section", text="  ")

    def test_the_wording_of_a_quotation_sent_stands(self):
        quotation = self.quotation()
        self.template.apply(quotation)
        quotation.mark_sent()
        with self.assertRaisesMessage(ValidationError, "revise it instead of editing it"):
            QuotationText.objects.create(quotation=quotation, kind="note", text="Late addition")
        text = quotation.texts.first()
        with self.assertRaisesMessage(ValidationError, "revise it instead of editing it"):
            text.delete()


class TemplateTests(TemplateTestCase):
    def test_applied_it_adds_its_section_line_and_note_in_their_places(self):
        quotation = self.quotation()
        lines, texts = self.template.apply(quotation)
        line = lines[0]
        self.assertEqual((line.quantity, line.unit_price, line.net_amount()),
                         (Decimal("20000"), Decimal("9.70"), Decimal("194000.00")))
        self.assertEqual(quotation.subtotal(), Decimal("194000.00"))
        self.assertEqual([(text.kind, text.position) for text in texts], [("section", 1), ("note", 2)])
        self.assertEqual([kind for kind, _ in quotation_rows(quotation)], ["text", "line", "text"])
        self.assertTrue(quotation.render_pdf().startswith(b"%PDF"))

        # Applied again after what is there: its section comes after the first line.
        _lines, again = self.template.apply(quotation)
        self.assertEqual([text.position for text in again], [2, 3])

        # Its reverse is the draft's own: what it added is removed while the quotation is a draft.
        for text in again:
            text.delete()
        _lines[0].delete()
        self.assertEqual(quotation.subtotal(), Decimal("194000.00"))

    def test_a_revision_keeps_the_wording_and_an_order_takes_the_priced_lines(self):
        quotation = self.quotation()
        self.template.apply(quotation)
        quotation.mark_sent()
        revision = quotation.create_revision(quotation_date=QUOTED)
        self.assertEqual([(text.kind, text.text, text.position) for text in revision.texts.all()],
                         [("section", "HDPE woven sacks", 1), ("note", "Rates ex-works; freight extra", 2)])
        revision.mark_sent()
        order = revision.accept(order_date=QUOTED)
        self.assertEqual([(line.quantity, line.unit_price) for line in order.lines.all()],
                         [(Decimal("20000.0000"), Decimal("9.70"))])

    def test_a_rep_applies_a_template_and_adds_a_note_over_the_api(self):
        carries_every_customer(self.dana.user)  # the customer is hers: the fixture gave it to the last rep made
        quotation = self.quotation()
        applied = self.dana.post(f"/api/sales/quotations/{quotation.pk}/apply_template/",
                                 {"template": self.template.pk}, format="json")
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(QuotationLine.objects.filter(quotation=quotation).count(), 1)
        noted = self.dana.post("/api/sales/quotation-texts/", {"quotation": quotation.pk, "kind": "note",
                                                               "text": "Delivery in two lots", "position": 5},
                               format="json")
        self.assertEqual(noted.status_code, 201, noted.content)
        made = self.dana.post("/api/sales/quotation-templates/", {"name": "Mine"}, format="json")
        self.assertEqual(made.status_code, 403)


class LeadMergeTests(CrmTestCase):
    def two(self):
        first = Lead.objects.get(pk=self.lead(company_name="Shree Cement", phone="", email="buy@shree.in")["id"])
        second = Lead.objects.get(pk=self.lead(company_name="Shree Cements Ltd", phone="98450 12345",
                                               email="")["id"])
        for summary in ("Called the plant", "Visited Pune office"):
            Activity.objects.create(kind="call", lead=second, summary=summary, done_on=STARTED)
        return first, second

    def test_merged_the_first_takes_the_seconds_phone_and_calls_and_undone_gives_them_back(self):
        first, second = self.two()
        merge = LeadMerge.merge(first, second, on_date=STARTED)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.phone, "98450 12345")
        self.assertEqual(first.email, "buy@shree.in")
        self.assertEqual(first.activities.count(), 2)
        self.assertEqual((second.status, second.merged_into), (LeadStatus.MERGED, first))
        with self.assertRaisesMessage(ValidationError, "merged into another; what it said then stands"):
            second.company_name = "Edited"
            second.save()

        merge.undo("Two plants of one group, bought separately", on_date=STARTED)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.phone, first.activities.count()), ("", 0))
        self.assertEqual((second.status, second.merged_into, second.activities.count()), ("new", None, 2))

    def test_refused_into_itself_closed_twice_and_without_a_reason(self):
        first, second = self.two()
        with self.assertRaisesMessage(ValidationError, "not merged into itself"):
            LeadMerge.merge(first, first)
        first.lose("Bought from a rival")
        with self.assertRaisesMessage(ValidationError, "only open leads are merged"):
            LeadMerge.merge(first, second)
        third = Lead.objects.get(pk=self.lead(company_name="Shree")["id"])
        merge = LeadMerge.merge(third, second, on_date=STARTED)
        with self.assertRaisesMessage(ValidationError, "Say why the two are not one lead"):
            merge.undo("")
        with self.assertRaisesMessage(ValidationError, "it stays"):
            Lead.objects.get(pk=second.pk).delete()

    def test_a_detail_edited_since_the_merge_stays_as_edited_when_it_is_undone(self):
        first, second = self.two()
        merge = LeadMerge.merge(first, second, on_date=STARTED)
        first.refresh_from_db()
        first.phone = "98450 99999"
        first.save()
        merge.undo("Two plants of one group", on_date=STARTED)
        first.refresh_from_db()
        self.assertEqual(first.phone, "98450 99999")
        self.assertEqual(Lead.objects.get(pk=second.pk).status, LeadStatus.NEW)

    def test_a_survivor_closed_since_the_merge_is_not_undone(self):
        first, second = self.two()
        merge = LeadMerge.merge(first, second, on_date=STARTED)
        first.refresh_from_db()
        first.lose("Went with a rival")
        with self.assertRaisesMessage(ValidationError, "what it was closed with stands"):
            merge.undo("Not one lead")

    def test_a_rep_merges_their_own_leads_over_the_api(self):
        first, second = self.two()
        merged = self.dana.post("/api/sales/lead-merges/merge/", {"survivor": first.pk, "merged": second.pk},
                                format="json")
        self.assertEqual(merged.status_code, 201, merged.content)
        theirs = Lead.objects.get(pk=self.lead(self.ravi, company_name="Ravi's")["id"])
        refused = self.dana.post("/api/sales/lead-merges/merge/", {"survivor": first.pk, "merged": theirs.pk},
                                 format="json")
        self.assertEqual(refused.status_code, 400)
        undone = self.dana.post(f"/api/sales/lead-merges/{merged.json()['id']}/undo/", {"reason": "Two plants"},
                                format="json")
        self.assertEqual(undone.status_code, 200, undone.content)


class ActivityPlanTests(CrmTestCase):
    def setUp(self):
        super().setUp()
        self.plan = ActivityPlan.objects.create(name="New lead")
        for kind, summary, days in (("call", "Introductory call", 1), ("visit", "Visit with samples", 7),
                                    ("call", "Follow up on the samples", 14)):
            ActivityPlanStep.objects.create(plan=self.plan, kind=kind, summary=summary, days_after=days)

    def test_started_it_plans_each_step_on_its_day_and_withdrawn_the_undone_go(self):
        lead = Lead.objects.get(pk=self.lead()["id"])
        made = self.plan.start(STARTED, lead=lead)
        self.assertEqual([(a.kind, a.due_on) for a in made],
                         [("call", datetime.date(2026, 12, 11)), ("visit", datetime.date(2026, 12, 17)),
                          ("call", datetime.date(2026, 12, 24))])
        self.assertEqual({a.owner for a in made}, {self.dana_party})
        self.assertEqual(follow_ups_due(self.dana.user, day=datetime.date(2026, 12, 17)), 2)
        with self.assertRaisesMessage(ValidationError, "already planned on"):
            self.plan.start(STARTED, lead=lead)
        made[0].done(datetime.date(2026, 12, 11))
        self.assertEqual(self.plan.withdraw(lead=lead), 2)
        self.assertEqual(list(lead.activities.values_list("summary", flat=True)), ["Introductory call"])
        with self.assertRaisesMessage(ValidationError, "waits to be done"):
            self.plan.withdraw(lead=lead)

    def test_refused_on_a_closed_lead_with_no_steps_or_out_of_use(self):
        lead = Lead.objects.get(pk=self.lead()["id"])
        empty = ActivityPlan.objects.create(name="Empty")
        with self.assertRaisesMessage(ValidationError, "has no steps to plan"):
            empty.start(STARTED, lead=lead)
        self.plan.is_active = False
        self.plan.save()
        with self.assertRaisesMessage(ValidationError, "no longer in use"):
            self.plan.start(STARTED, lead=lead)
        lead.lose("No budget")
        with self.assertRaisesMessage(ValidationError, "nothing is planned on it"):
            ActivityPlan.objects.create(name="Other").start(STARTED, lead=lead)

    def test_a_rep_starts_a_plan_on_their_lead_and_not_on_anothers(self):
        mine = self.lead()["id"]
        started = self.dana.post("/api/sales/activity-plans/start/", {"plan": self.plan.pk, "lead": mine,
                                                                      "start_on": "2026-12-10"}, format="json")
        self.assertEqual(started.status_code, 201, started.content)
        self.assertEqual(started.json()["due"], ["2026-12-11", "2026-12-17", "2026-12-24"])
        theirs = self.lead(self.ravi, company_name="Ravi's")["id"]
        refused = self.dana.post("/api/sales/activity-plans/start/", {"plan": self.plan.pk, "lead": theirs},
                                 format="json")
        self.assertEqual(refused.status_code, 400)
        withdrawn = self.dana.post("/api/sales/activity-plans/withdraw/", {"plan": self.plan.pk, "lead": mine},
                                   format="json")
        self.assertEqual(withdrawn.json(), {"withdrawn": 3})
        self.assertEqual(self.dana.post("/api/sales/activity-plans/", {"name": "Mine"}, format="json").status_code,
                         403)
