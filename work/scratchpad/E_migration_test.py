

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
