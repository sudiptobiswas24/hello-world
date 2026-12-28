

class TheNotesPrintThePolicyKeptTests(AfterReview):
    def test_f8_a_category_changed_for_assets_to_come_does_not_rewrite_a_past_year(self):
        s1 = self.in_service("120000", D(2026, 4, 15), "6000", name="S1")
        s1.depreciate(through=D(2027, 3, 31))
        self.category.method = DepreciationMethod.SCHEDULE_II_WDV
        self.category.residual_percent = Decimal("10")
        self.category.residual_justification = "Scrap by weight."
        self.category.save()
        [row] = fixed_asset_schedule(D(2026, 4, 1), D(2027, 3, 31))["rows"]
        self.assertEqual((row["method"], row["residual_percent"], row["residual_justification"], row["part_c_life_years"]),
                         ("Straight line, Schedule II", Decimal("5.00"), "", 15))

    def test_f8_the_justification_printed_is_the_one_its_residual_went_into_service_under(self):
        self.category.residual_percent = Decimal("10")
        self.category.residual_justification = "Steel holds ten per cent as scrap."
        self.category.save()
        asset = self.in_service("120000", D(2026, 4, 15), "12000", name="S1")
        self.assertEqual(asset.residual_justification, "Steel holds ten per cent as scrap.")
        self.category.residual_justification = "Sold by weight to the foundry."
        self.category.save()
        [row] = fixed_asset_schedule(D(2026, 4, 1), D(2027, 3, 31))["rows"]
        self.assertEqual((row["residual_percent"], row["residual_justification"]),
                         (Decimal("10.00"), "Steel holds ten per cent as scrap."))

    def test_f8_a_residual_within_five_per_cent_keeps_no_justification_and_the_api_does_not_set_one(self):
        self.category.residual_percent = Decimal("10")
        self.category.residual_justification = "Steel holds ten per cent as scrap."
        self.category.save()
        asset = self.in_service("120000", D(2026, 4, 15), "6000", name="S1")
        self.assertEqual(asset.residual_justification, "")
        changed = self.as_role("Controller").patch(f"/api/assets/assets/{asset.pk}/",
                                                   {"residual_justification": "Typed."}, format="json")
        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertEqual(changed.json()["residual_justification"], "")
        self.assertEqual(FixedAsset.objects.get(pk=asset.pk).residual_justification, "")


# Slow: it unwinds the later migrations and replays them.
@tag("migration")
class TheJustificationKeptOnUpgradeMigrationTests(TransactionTestCase):
    """
    Upgraded, an asset already in service with a residual above 5% of its cost keeps its category's justification,
    which is what the notes printed for it until now; one within 5%, a draft and a cancelled asset keep none.
    """

    before = [("assets", "0010_schedule_ii_depreciation")]
    after = [("assets", "0011_residual_justification_kept")]

    def test_each_asset_above_five_per_cent_keeps_the_justification_printed_for_it(self):
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        now = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
        account = now.get_model("accounting", "Account")
        plant, accumulated, expense = (account.objects.create(code=code, name=code, account_type=kind) for code, kind in (
            ("1500", "asset"), ("1590", "asset"), ("6100", "expense")))
        category = apps.get_model("assets", "AssetCategory").objects.create(
            code="PLANT", name="Plant", asset_account_id=plant.pk, accumulated_account_id=accumulated.pk,
            expense_account_id=expense.pk, method="schedule_ii_slm", residual_percent=Decimal("10"),
            residual_justification="Scrap by weight.")
        asset = apps.get_model("assets", "FixedAsset")

        def made(name, status, salvage, method="schedule_ii_slm"):
            asset.objects.create(name=name, category=category, status=status, cost=Decimal("120000"),
                                 salvage_value=Decimal(salvage), acquisition_date=datetime.date(2026, 4, 1),
                                 life_months=180, method=method if status != "draft" else "")

        made("Above, in service", "in_service", "12000")
        made("Above, disposed", "disposed", "6000.01")
        made("At five per cent", "in_service", "6000")
        made("Straight line", "in_service", "12000", method="straight_line")
        made("A draft", "draft", "12000")
        made("Cancelled", "cancelled", "12000")

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        asset = executor.loader.project_state(self.after).apps.get_model("assets", "FixedAsset")
        self.assertEqual(sorted(asset.objects.values_list("name", "residual_justification")), [
            ("A draft", ""), ("Above, disposed", "Scrap by weight."), ("Above, in service", "Scrap by weight."),
            ("At five per cent", ""), ("Cancelled", ""), ("Straight line", "")])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
