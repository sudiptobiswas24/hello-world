"""
The stores reports that had an API and no screen (stock ageing, movement summary, batches expiring, consignment on
hand) now have one each: read here as the people the registry offers them to, and refused to those it does not.
"""

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

AGEING = "/api/inventory/stock-reports/aging/"
SUMMARY = "/api/inventory/stock-reports/movements/?start=2026-12-01&end=2026-12-31"
EXPIRING = "/api/inventory/lots/expiring/?before=2027-01-31"
CONSIGNMENT = "/api/purchasing/purchasing-reports/consignment/"


class TheReportScreensReadAsTheirPeople(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)

    def login(self, role):
        user = User.objects.create_user(role.replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def codes(self, client):
        return [client.get(url).status_code for url in (AGEING, SUMMARY, EXPIRING, CONSIGNMENT)]

    def test_the_stores_head_reads_all_four(self):
        self.assertEqual(self.codes(self.login("Stores Manager")), [200, 200, 200, 200])

    def test_the_store_reads_quantities_but_not_the_summary_kept_with_stock_value(self):
        # The registry offers movement-summary to inventory.view_stock_value, as the server asks (O331).
        self.assertEqual(self.codes(self.login("Warehouse Staff")), [200, 403, 200, 200])

    def test_a_sales_rep_reads_none_of_the_stock_ledger_reports(self):
        codes = self.codes(self.login("Sales Rep"))
        self.assertEqual((codes[0], codes[1]), (403, 403))
