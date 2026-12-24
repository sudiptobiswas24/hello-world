from django.apps import AppConfig


class AssetsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.assets"
    verbose_name = "Fixed assets"

    def ready(self):
        from apps.accounting.models import register_close_check

        from .models import depreciation_owed

        # A period closes with every month's charge in it (O29).
        register_close_check(depreciation_owed)

        from apps.accounting.annual import register_heading_hint

        from .models import schedule_headings

        # An account a category books fixed assets to is reported as property, plant and equipment (L30).
        register_heading_hint(schedule_headings)

        from apps.accounting.models import register_bank_movements

        from .models import disposals_banked

        # A sale paid into a bank is matched on its statement, not posted there again (O729).
        register_bank_movements(disposals_banked)
