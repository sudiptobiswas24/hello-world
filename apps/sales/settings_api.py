"""Where the sales side's own money lands and which charge is freight: one record, kept by the controller."""

from rest_framework import viewsets

from apps.core.api import ModelSerializer
from apps.core.audit import AuditableViewSetMixin

from .sales_settings import SalesSettings


class SalesSettingsSerializer(ModelSerializer):
    class Meta:
        model = SalesSettings
        exclude = ["created_at", "updated_at", "created_by", "updated_by"]


class SalesSettingsViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    serializer_class = SalesSettingsSerializer
    queryset = SalesSettings.objects.all()
    http_method_names = ["get", "patch", "put", "head", "options"]

    def get_queryset(self):
        # The one record, made on first sight as the code that reads it does.
        SalesSettings.get()
        return SalesSettings.objects.all()
