"""
The GST figures and rates the law sets from a day (L14), on the dated-rate
screen and rules TDS, TCS and the bank rate share (accounting.tds_api): one
confirm, one "kept because", so a fix to one is a fix to all (mistake 5).
"""

from rest_framework import serializers

from apps.accounting.tds_api import KeptBecauseMixin, TcsRateViewSet
from apps.core.api import ModelSerializer

from .figures import GstFigure
from .rates import GstRate


class GstFigureSerializer(KeptBecauseMixin, ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = GstFigure
        fields = ["id", "kind", "kind_label", "applies_from", "value", "authority", "confirmed_by", "confirmed_on",
                  "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class GstFigureViewSet(TcsRateViewSet):
    """A figure the GST law sets from a day: the interest rate, the late fee and its ceilings, the e-invoice window."""

    queryset = GstFigure.objects.all()
    serializer_class = GstFigureSerializer
    filter_fields = ["kind"]
    search_fields = ["kind", "authority"]
    action_permission_map = {"confirm": "gst.confirm_gstfigure"}
    READ_AS = {}


class GstRateSerializer(KeptBecauseMixin, ModelSerializer):
    class Meta:
        model = GstRate
        fields = ["id", "hsn", "description", "applies_from", "rate_percent", "authority", "confirmed_by",
                  "confirmed_on", "kept_because"]
        read_only_fields = ["confirmed_by", "confirmed_on"]


class GstRateViewSet(TcsRateViewSet):
    """The GST rate the law sets for an HSN from a day: an invoice is e-invoiced only at its day's rate."""

    queryset = GstRate.objects.all()
    serializer_class = GstRateSerializer
    filter_fields = ["hsn"]
    search_fields = ["hsn", "description", "authority"]
    action_permission_map = {"confirm": "gst.confirm_gstrate"}
    READ_AS = {}
