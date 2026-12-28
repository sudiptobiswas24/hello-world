from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.accounting.models import JournalLine
from apps.core.api import NOT_NEGATIVE, number, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import day_that_has_come, lock_rows, to_date

from .models import (
    AssetCategory,
    AssetStatus,
    DepreciationEntry,
    FixedAsset,
    asset_register,
)
from .serializers import (
    AssetCategorySerializer,
    DepreciationEntrySerializer,
    FixedAssetSerializer,
)


def _run(callable_, *args, **kwargs):
    """Let a model's refusal reach the caller as the sentence it wrote."""
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.messages)


def _date(request, name):
    value = request.data.get(name) or request.query_params.get(name)
    try:
        return to_date(value) if value else None
    except (TypeError, ValueError):
        raise DRFValidationError([f"{name} must be a date."])


class AssetCategoryViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = AssetCategory.objects.all()
    serializer_class = AssetCategorySerializer
    filter_fields = ["is_active", "method"]
    search_fields = ["code", "name"]


class DepreciationEntryViewSet(viewsets.ReadOnlyModelViewSet):
    """Each month charged — a record, made only by depreciating."""

    queryset = DepreciationEntry.objects.select_related("asset").all()
    serializer_class = DepreciationEntrySerializer
    filter_fields = ["asset"]
    date_field = "period_end"


class FixedAssetViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    Fixed assets, and the four things that happen to one: going into
    service, being depreciated, being disposed of, and — for a draft
    capitalised from a bill — being un-capitalised.

    Disposing of an asset takes its own permission, because it takes
    value off the balance sheet and books a loss; a clerk who can
    register a lathe is not thereby someone who can write one off.
    """

    queryset = FixedAsset.objects.select_related("category", "vendor").all()
    serializer_class = FixedAssetSerializer
    filter_fields = ["category", "status", "parent"]
    search_fields = ["number", "name"]
    date_field = "acquisition_date"
    # Depreciating, capitalising and undoing it all post to the ledger:
    # they take the right to post, not merely the right to add an asset.
    action_permission_map = {
        "dispose": "assets.dispose_fixedasset",
        # Whoever may write an asset off may take back writing it off in error.
        "reinstate": "assets.dispose_fixedasset",
        "depreciate": "accounting.post_journalentry",
        "depreciate_all": "accounting.post_journalentry",
        "place_in_service": "accounting.post_journalentry",
        "uncapitalise": "accounting.post_journalentry",
        "remove_opening": "accounting.post_journalentry",
        # A part split off a draft, or rejoined to it: the asset is edited, nothing is posted.
        "split_off": "assets.change_fixedasset",
        "rejoin": "assets.change_fixedasset",
    }

    @action(detail=True, methods=["post"], url_path="place-in-service")
    def place_in_service(self, request, pk=None):
        takes_only(request.data, "on_date")
        asset = self.get_object()
        _run(asset.place_in_service, on_date=_date(request, "on_date"))
        return Response(self.get_serializer(asset).data)

    @action(detail=True, methods=["post"])
    def depreciate(self, request, pk=None):
        takes_only(request.data, "through")
        asset = self.get_object()
        made = _run(asset.depreciate, through=_date(request, "through"))
        return Response({
            "charged": [
                {"period_end": row.period_end, "amount": row.amount}
                for row in made
            ],
            "asset": self.get_serializer(asset).data,
        })

    @action(detail=True, methods=["post"])
    def dispose(self, request, pk=None):
        """
        Take it off the books and book what it was sold for (O729): `paid_into`, a bank or cash account the money
        went into, or `buyer`, who owes it until the sale invoice (raised with the category's proceeds account on
        its line) clears it.
        """
        takes_only(request.data, "memo", "on_date", "proceeds", "buyer", "paid_into")
        from apps.accounting.models import Account
        from apps.core.api import record_or_404
        from apps.core.models import Party

        buyer = record_or_404(Party, request.data["buyer"], "buyer") if request.data.get("buyer") else None
        paid_into = (record_or_404(Account, request.data["paid_into"], "paid_into")
                     if request.data.get("paid_into") else None)
        asset = self.get_object()
        # Money, to the paisa, at the column the entry books it in: a journal line holds 18 digits, 2 of them places.
        proceeds = number(request.data, "proceeds", field=JournalLine._meta.get_field("debit"), sign=NOT_NEGATIVE,
                          default="0")
        _run(
            asset.dispose, on_date=_date(request, "on_date"), proceeds=proceeds,
            memo=request.data.get("memo", ""), buyer=buyer, paid_into=paid_into,
        )
        return Response(self.get_serializer(asset).data)

    @action(detail=True, methods=["post"])
    def reinstate(self, request, pk=None):
        """A disposal recorded in error, taken back: `on_date` only matters where its month has closed."""
        takes_only(request.data, "memo", "on_date")
        asset = self.get_object()
        _run(asset.reinstate, on_date=_date(request, "on_date"), memo=request.data.get("memo", ""))
        return Response(self.get_serializer(asset).data)

    @action(detail=True, methods=["post"], url_path="remove-opening")
    def remove_opening(self, request, pk=None):
        """An asset typed in by hand, taken off the books while nothing else is posted against it."""
        takes_only(request.data, "memo", "on_date")
        asset = self.get_object()
        _run(asset.remove_opening, on_date=_date(request, "on_date"), memo=request.data.get("memo", ""))
        return Response(self.get_serializer(asset).data)

    @action(detail=True, methods=["post"])
    def uncapitalise(self, request, pk=None):
        takes_only(request.data, "on_date")
        asset = self.get_object()
        _run(asset.uncapitalise, on_date=_date(request, "on_date"))
        return Response(self.get_serializer(asset).data)

    @action(detail=False, methods=["post"], url_path="depreciate-all")
    def depreciate_all(self, request):
        """
        The month-end run: every asset in service, charged through
        `through`. All or nothing — a run that stops half-way leaves a
        month charged for some machines and not others.
        """
        takes_only(request.data, "through")
        through = _date(request, "through")
        if through is not None:
            # Refused with nothing in service too: the run is not a way past the rule.
            _run(day_that_has_come, through, "Depreciation is not run through")
        charged = []
        with transaction.atomic():
            # Every asset in service held in key order first, then charged in the register's order (O257):
            # held one by one as charged, two runs at once could each hold one the other wanted next.
            assets = list(FixedAsset.objects.filter(status=AssetStatus.IN_SERVICE))
            lock_rows(*assets)
            for asset in assets:
                if asset.status != AssetStatus.IN_SERVICE:
                    continue  # disposed of while this run waited for it
                for row in _run(asset.depreciate, through=through):
                    charged.append({
                        "asset": asset.number, "period_end": row.period_end,
                        "amount": row.amount,
                    })
        return Response({"charged": charged})

    @action(detail=True, methods=["post"], url_path="split-off")
    def split_off(self, request, pk=None):
        """A component with a life of its own split off a draft (Schedule II): the new part is answered."""
        takes_only(request.data, "name", "cost", "life_months", "salvage_value")
        asset = self.get_object()
        name = str(request.data.get("name") or "").strip()
        if not name:
            raise DRFValidationError({"name": ["Say what the part is."]})
        money = FixedAsset._meta.get_field("cost")
        part = _run(asset.split_off, name=name, cost=number(request.data, "cost", field=money),
                    life_months=int(number(request.data, "life_months", 0, digits=5)),
                    salvage_value=number(request.data, "salvage_value", field=money, sign=NOT_NEGATIVE, default=None))
        return Response(self.get_serializer(part).data, status=201)

    @action(detail=True, methods=["post"])
    def rejoin(self, request, pk=None):
        """The reverse of split-off: a draft part back into its machine. The machine is answered."""
        takes_only(request.data)
        part = self.get_object()
        machine = _run(part.rejoin)
        return Response(self.get_serializer(machine).data)

    @action(detail=False, methods=["get"])
    def schedule(self, request):
        """The fixed-asset schedule for the notes, from `start` to `end` (assets.notes)."""
        from .notes import fixed_asset_schedule

        start, end = _date(request, "start"), _date(request, "end")
        if start is None or end is None:
            raise DRFValidationError(["Give the period: start and end."])
        return Response(_run(fixed_asset_schedule, start, end))

    @action(detail=False, methods=["get"])
    def register(self, request):
        """Cost, depreciation and net book value as they stood on `as_of`."""
        category = None
        code = request.query_params.get("category")
        if code:
            category = AssetCategory.objects.filter(code=code).first()
            if category is None:
                raise DRFValidationError([f"No asset category {code}."])
        rows = _run(asset_register, as_of=_date(request, "as_of"),
                    category=category)
        return Response([
            {
                "asset": row["asset"].number,
                "name": row["asset"].name,
                "category": row["category"].code,
                "state": row["state"],
                "cost": row["cost"],
                "accumulated": row["accumulated"],
                "net_book_value": row["net_book_value"],
                "monthly_charge": row["monthly_charge"],
            }
            for row in rows
        ])
