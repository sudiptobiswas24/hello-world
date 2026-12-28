"""A record's paper over the API (g106), apart from apps.core.api, which DRF loads as it defines its own views."""

from django.http import HttpResponse
from rest_framework.decorators import action


class PrintsItsPaper:
    """
    A record's paper, under the record's own read permission (g106): `paper` renders it, given the record. The
    stores' papers share this rather than copy the purchase order's action four times.
    """

    paper = None

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        document = self.get_object()
        response = HttpResponse(self.paper(document), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{document.number or f"draft-{document.pk}"}.pdf"'
        return response
