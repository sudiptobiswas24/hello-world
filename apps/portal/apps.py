from django.apps import AppConfig


class PortalConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.portal"
    label = "portal"
    verbose_name = "Customer portal"

    def ready(self):
        # Its logins are a customer's people: core fences them off the office (apps/core/outside.py).
        from apps.core.outside import register_outside

        from .models import PortalKind

        register_outside(PortalKind())
        # What a customer may be told by WhatsApp that is worked out, not stored (apps/core/whatsapp.py).
        from .told import register

        register()
