"""
A row made primary takes the flag from the others in its save() (core.models.take_primary), and the API leaves it
to save() (g102b). DRF 3.18.3, brought in by g102 for its published vulnerabilities, asks a conditional unique
constraint before save() runs, and refused a second address or contact made primary, 400; the bank account is the
third of the kind. The database's constraint stays the floor beneath save().
"""

from django.db import IntegrityError, transaction

from .models import PartyBankAccount, PartyRoleAssignment
from .tests_settings_screens import SettingsTestCase, as_


class TheBankAccountToo(SettingsTestCase):
    def test_a_second_account_made_primary_over_the_api_takes_it(self):
        first = PartyBankAccount.objects.create(party=self.customer, account_name="Current", account_number="001",
                                                is_primary=True)
        second = PartyBankAccount.objects.create(party=self.customer, account_name="Cash credit", account_number="002")
        response = as_("Purchasing Clerk").patch(f"/api/core/bank-accounts/{second.pk}/", {"is_primary": True},
                                                 format="json")
        self.assertEqual(response.status_code, 200, response.content)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.is_primary, second.is_primary), (False, True))

    def test_written_around_save_the_database_still_refuses_two(self):
        PartyBankAccount.objects.create(party=self.customer, account_name="Current", account_number="001",
                                        is_primary=True)
        second = PartyBankAccount.objects.create(party=self.customer, account_name="Cash credit", account_number="002")
        with self.assertRaises(IntegrityError), transaction.atomic():
            PartyBankAccount.objects.filter(pk=second.pk).update(is_primary=True)


class OnlyTheRuleSaveKeepsIsLeftToIt(SettingsTestCase):
    def test_a_model_without_the_rule_keeps_its_validators(self):
        from .api import ModelSerializer

        class RoleSerializer(ModelSerializer):
            class Meta:
                model = PartyRoleAssignment
                fields = ["party", "role"]

        self.assertFalse(hasattr(PartyRoleAssignment, "TAKES_OVER"))
        kept = RoleSerializer().get_unique_together_validators()
        self.assertTrue(kept)
        self.assertEqual(len(kept), len(super(ModelSerializer, RoleSerializer()).get_unique_together_validators()))
        duplicate = RoleSerializer(data={"party": self.customer.pk, "role": "customer"})
        self.assertFalse(duplicate.is_valid())
