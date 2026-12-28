import re, pathlib
p = pathlib.Path("apps/inventory/tests_classification.py")
s = p.read_text()
start = s.index("class ConsumptionIsNetOfWhatCameBackToStores")
new = '''class ConsumptionIsNetOfWhatCameBackToStores(ClassifiedByConsumptionAndCountedByClass):
    """
    O761, the 24 December drive (inv4): a store issue returned in full still counted as consumed, because a return
    to stores books a receipt and consumption read issues alone. A return nets against its own issue: only an issue
    the period counts, and in that issue's month. Numbers: /home/user/work/calc_w1f-inv/inv4.py and inv4_review.py.
    """

    test_classes_worked_out_as_run_and_kept = test_the_cycle_count_counts_what_its_class_says_is_due = None

    def setUp(self):
        super().setUp()
        from apps.accounting.analytic import CostCentre
        from apps.core.models import Party, PartyRole, PartyRoleAssignment
        from apps.hr.models import Department, Employee

        self.maint = Department.objects.create(code="MAINT", name="Maintenance",
                                               centre=CostCentre.objects.create(code="LOOM", name="Loom shed"))
        person = Party.objects.create(code="E-1", name="Ganesh")
        PartyRoleAssignment.objects.create(party=person, role=PartyRole.EMPLOYEE)
        self.ganesh = Employee.objects.create(party=person, employee_number="E-1",
                                              hire_date=datetime.date(2025, 1, 1), department=self.maint)
        self.spares = Account.objects.create(code="6310", name="Spares consumed", account_type=AccountType.EXPENSE)
        if not Company.objects.exists():
            from apps.core.models import Currency

            Company.objects.create(name="Plant", base_currency=Currency.objects.create(code="INR", name="Rupee",
                                                                                      is_base=True),
                                   default_inventory_account=self.inventory)
        self.boss = User.objects.create_superuser("boss")

    def bearings_out_and_back(self, issued_on, issued, returned_on, returned):
        """A store issue of bearings, posted, and a return of part or all of it, posted."""
        from .issues import StoreIssue, StoreIssueLine, StoreReturn, StoreReturnLine

        issue = StoreIssue.objects.create(issue_date=issued_on, warehouse=self.store, department=self.maint,
                                          expense_account=self.spares, receiver=self.ganesh)
        StoreIssueLine.objects.create(issue=issue, item=self.items["BEARING"], quantity=D(issued))
        issue.post(by=self.boss)
        back = StoreReturn.objects.create(issue=issue, return_date=returned_on)
        StoreReturnLine.objects.create(store_return=back, issue_line=issue.lines.get(), quantity=D(returned))
        back.post()

    def bearing(self, run):
        row = next(row for row in run["rows"] if row["item_label"].startswith("BEARING"))
        return (row["consumption_quantity"], row["consumption_value"], row["months_used"], row["variation"],
                row["xyz"])

    def test_a_return_to_stores_is_not_consumed(self):
        """3 bearings out on 15 November at 250, 1 back on the 20th: 6 used and 1,500.00, not 7 and 1,750.00."""
        self.bearings_out_and_back(datetime.date(2026, 11, 15), "3", datetime.date(2026, 11, 20), "1")
        run = self.run_it()
        self.assertEqual(run["total_value"], "48500.00")
        self.assertEqual(self.bearing(run), ("6.0000", "1500.00", 1, "1.4142", "Z"))

    def test_a_return_of_an_issue_before_the_period_takes_nothing_off_it(self):
        """
        Review of inv4: 10 bearings out on 20 August, before the period, and all 10 back on 5 September, in it.
        The August issue was never the period's, so its return is not either: BEARING still reads its 4 in
        November, 1,000.00 and 1.4142. Netting it read -6, a value held at 0.00, no variation, and a total of
        47,000.00, so a return could push an item down to C/Z and stretch its count interval.
        """
        self.bearings_out_and_back(datetime.date(2026, 8, 20), "10", datetime.date(2026, 9, 5), "10")
        run = self.run_it()
        self.assertEqual(run["total_value"], "48000.00")
        self.assertEqual(self.bearing(run), ("4.0000", "1000.00", 1, "1.4142", "Z"))

    def test_a_return_nets_in_its_issues_month(self):
        """
        3 bearings out on 15 September, 1 back on 20 October: September used 2, October nothing, November 4, so the
        variation is 0.8165 (Y). Netted in the month it came back, October would read -1 and the variation 1.0801
        (Z): a month cannot use less than nothing.
        """
        self.bearings_out_and_back(datetime.date(2026, 9, 15), "3", datetime.date(2026, 10, 20), "1")
        run = self.run_it()
        self.assertEqual(run["total_value"], "48500.00")
        self.assertEqual(self.bearing(run), ("6.0000", "1500.00", 2, "0.8165", "Y"))
'''
s = s[:start] + new
p.write_text(s)
