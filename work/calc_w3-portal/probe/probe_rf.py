from django.contrib.auth.models import Group, User
from apps.core import tests_whatsapp as tw
from apps.core.rules import Rule
from apps.sales.models import Invoice


class P(tw.RuleMakerReviewTests):
    def test_probe(self):
        from apps.core import rules
        from apps.core.chatter import FollowUp
        keeper = self.keeper()
        anita = self.maker("anita", "sales.view_invoice", "core.add_rule", "core.view_rule")
        rule = Rule.objects.create(name="Tell AR of posted invoices", model=tw.kind(Invoice), event="posted",
                                   action="notify", notify_role=Group.objects.get(name="AR Manager"),
                                   message="Posted", created_by=anita, updated_by=anita)
        anita.is_active = False
        real = FollowUp.objects.create
        def create(**kw):
            try:
                return real(**kw)
            except Exception as e:
                print("PROBE create raised", type(e).__name__, e)
                raise
        FollowUp.objects.create = create
        orig = rules.maker_out_of_reach
        def mor(setter):
            print("PROBE maker_out_of_reach", setter, User.objects.get(pk=setter.pk).is_active)
            return orig(setter)
        rules.maker_out_of_reach = mor
        anita.save()
        print("PROBE followups", list(FollowUp.objects.values_list("assigned_to__username", "summary")))
