import os
import sys
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db import models, transaction
from django.db.models import Q, Sum

from apps.core.models import numbering_first, Extensible, AuditModel, UnitOfMeasure, to_date


QUANTITY_PLACES = Decimal("0.0001")


def shown_quantity(quantity):
    """A quantity as a sentence shows it: no trailing places (PostgreSQL sums at the column's scale, 100.0000), and
    never "-0"."""
    return format((Decimal(quantity) + 0).normalize(), "f")


def summed_quantity(total):
    """
    A Sum of movement quantities at the column's four places, whichever database summed it: SQLite sums through a
    float (a batch read "30.7281000000000" on its screen, the 24 December drive, inv9), PostgreSQL at the column's
    scale. Nothing summed is nought, a Decimal.
    """
    return (total if total is not None else Decimal("0")).quantize(QUANTITY_PLACES)


class Warehouse(AuditModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    address = models.TextField(blank=True)
    consignment_vendor = models.ForeignKey(
        "core.Party", null=True, blank=True, on_delete=models.PROTECT,
        related_name="consignment_warehouses",
        help_text="Set when the stock here belongs to a vendor until it is used. "
                  "It is on the premises and not on the books.",
    )
    held_for = models.ForeignKey(
        "core.Party", null=True, blank=True, on_delete=models.PROTECT,
        related_name="held_warehouses",
        help_text="Set when the stock here is a customer's, sent to be worked on. "
                  "On the premises, not on the books, and for that customer's "
                  "work only.",
    )
    is_quarantine = models.BooleanField(
        default=False,
        help_text="Holds goods received but not yet accepted. The stock is owned and "
                  "valued; it simply may not be shipped until someone has looked at it.",
    )
    receipt_route = models.CharField(
        max_length=16, default="direct",
        choices=[
            ("direct", "Straight to stock"),
            ("input", "Receiving bay, then stock"),
            ("inspect", "Receiving bay, then inspection, then stock"),
        ],
        help_text="How many places goods pass through on the way in. Declared here "
                  "rather than remembered on every order line, because it is a fact "
                  "about the building.",
    )
    input_warehouse = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="receives_for",
        help_text="The bay goods land in before they are put away. Stock here is "
                  "owned and valued and has not been put anywhere yet.",
    )
    quality_warehouse = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="inspects_for",
        help_text="Where goods wait to be looked at. Must be a quarantine "
                  "warehouse, which is what stops them being shipped.",
    )
    requires_bins = models.BooleanField(
        default=False,
        help_text="Every movement in or out must name a bin. Off by default, so "
                  "turning it on is a decision rather than something a warehouse "
                  "acquires by accident — and stock booked in before it was turned "
                  "on stays readable through unbinned().",
    )
    is_transit = models.BooleanField(
        default=False,
        help_text="Holds stock that has left one warehouse and not yet arrived at "
                  "another. Owned and valued like any other shelf — it is simply on "
                  "a lorry, so nothing can be picked from it.",
    )
    is_out_for_repair = models.BooleanField(
        default=False,
        help_text="Holds the company's goods sent out on a returnable gate pass: at the repairer's, still owned "
                  "and valued, and on no shelf anybody may pick from (O730). Only a gate pass moves stock in or out.",
    )
    allow_negative_stock = models.BooleanField(
        default=False,
        help_text="Permit shipping more than is on hand (backorders, in-transit stock).",
    )
    is_active = models.BooleanField(default=True)
    receives_by_default = models.BooleanField(
        default=False,
        help_text="Where goods are received when a purchase order line or a requisition names no "
                  "warehouse: planning counts such a line here and nowhere else (O415). One at most.",
    )

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["receives_by_default"], condition=Q(receives_by_default=True),
                                    name="one_default_receiving_warehouse"),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"

    @classmethod
    def default_receiving(cls):
        """
        The warehouse a line naming none is received into and planned in: the one marked, or on a site with
        a single warehouse that receives to stock (receiving_to_stock), that one. None where there are two or more and none is marked, which
        go_live_check fails: such a line then belongs to no warehouse's plan rather than to every one's.
        """
        marked = cls.objects.filter(receives_by_default=True, is_active=True).first()
        if marked is not None:
            return marked
        usable = list(cls.receiving_to_stock()[:2])
        return usable[0] if len(usable) == 1 else None

    @classmethod
    def receiving_to_stock(cls):
        """
        Active warehouses goods can be received into as stock: not a quarantine bay, not transit, and not a
        vendor's or customer's stock. A main store with an inspection bay beside it has one, and it is the default.
        """
        return cls.shelves()

    @classmethod
    def shelves(cls):
        """
        Active warehouses somebody may pick from: nobody_picks_from(), asked of the table. What a gate pass's
        goods leave from is offered from these, as its approval asks (the 24 December drive, inv16).
        """
        return cls.objects.filter(is_active=True, is_quarantine=False, is_transit=False, is_out_for_repair=False,
                                  consignment_vendor__isnull=True, held_for__isnull=True)

    @classmethod
    def named_or_defaulted(cls, warehouse, field="warehouse"):
        """
        A filter for the lines that belong to `warehouse`: those naming it, and, in the default receiving
        warehouse only, those naming none (O415). Counted in every warehouse, a requisition naming none was
        supply to the finished-goods godown too, and its plan advised cancelling the polymer the plant needed.
        """
        named = Q(**{field: warehouse})
        default = cls.default_receiving()
        if default is not None and warehouse is not None and default.pk == warehouse.pk:
            return named | Q(**{f"{field}__isnull": True})
        return named

    def owner(self):
        """Whose stock this is, when it is not the company's."""
        return self.consignment_vendor or self.held_for

    def holds_others_goods(self):
        """
        Stock on the premises and off the books: a vendor's until drawn, a
        customer's until worked on. One question, asked by every place that
        must not pick, plan, transfer or value it, so a third kind of owner
        is one change here rather than a hunt.
        """
        return bool(self.consignment_vendor_id or self.held_for_id)

    def nobody_picks_from(self):
        """
        Stock here is owned or held and on no shelf anybody may pick from: in quarantine, in transit, out for
        repair on a gate pass (O730), or another's
        goods. One rule for what is available, what a reorder rule counts and what planning plans against: the
        reorder rule kept its own copy and lost it in a rewrite (O687).
        """
        return self.is_quarantine or self.is_transit or self.is_out_for_repair or self.holds_others_goods()

    def receipt_steps(self):
        """
        Every place arriving goods pass through, in order, ending here.

        One entry for a warehouse that receives straight to stock, which
        is what every warehouse did before this and what most still do.
        """
        if self.receipt_route == "input":
            return [self.input_warehouse, self]
        if self.receipt_route == "inspect":
            return [self.input_warehouse, self.quality_warehouse, self]
        return [self]

    def first_receipt_step(self):
        """Where arriving goods actually land."""
        return self.receipt_steps()[0]

    def next_receipt_step(self, after):
        """
        The place after `after` on the way in, or None at the end.

        Answered by position rather than by name, so a route that puts
        the same warehouse in twice still moves forward.
        """
        steps = self.receipt_steps()
        for index, step in enumerate(steps[:-1]):
            if step is not None and after is not None and step.pk == after.pk:
                return steps[index + 1]
        return None

    def clean(self):
        if self.consignment_vendor_id and self.held_for_id:
            raise ValidationError(
                f"{self.code} cannot hold a vendor's stock and a customer's at once."
            )
        if self.receipt_route in ("input", "inspect") and self.input_warehouse is None:
            raise ValidationError(
                f"{self.code} receives through a bay and has not said which."
            )
        if self.receipt_route == "inspect" and self.quality_warehouse is None:
            raise ValidationError(
                f"{self.code} inspects on receipt and has not said where."
            )
        if self.quality_warehouse is not None and not self.quality_warehouse.is_quarantine:
            # Quarantine is what stops the goods being shipped. A quality
            # step that anybody can pick from is not a quality step.
            raise ValidationError(
                f"{self.quality_warehouse} is not a quarantine warehouse, so goods "
                "waiting there could be shipped before anyone looked at them."
            )
        for step, label in (
            (self.input_warehouse, "receiving bay"),
            (self.quality_warehouse, "inspection area"),
        ):
            if step is None:
                continue
            if self.pk and step.pk == self.pk:
                raise ValidationError(f"{self.code} cannot be its own {label}.")
            if step.receipt_route != "direct":
                # Otherwise arriving goods route into a bay that routes
                # them into another bay, and nothing says where they stop.
                raise ValidationError(
                    f"{step.code} is a {label} and must itself receive straight to "
                    "stock, or goods would route into it forever."
                )

    def save(self, *args, **kwargs):
        self.clean()
        if self.pk:
            before = Warehouse.objects.filter(pk=self.pk).values(
                "consignment_vendor_id", "held_for_id", "is_out_for_repair").first()
            if (before and before["is_out_for_repair"] != self.is_out_for_repair
                    and self.movements.exists()):
                # Out for repair is where a gate pass put goods, and pickable stock is not (O730): turned either way
                # with stock on it, goods at a repairer would become pickable, or a shelf's stock would leave it.
                raise ValidationError(f"Stock has moved through {self.code}; whether it holds goods out for repair "
                                      "cannot change. Open another warehouse.")
            changed = before and (before["consignment_vendor_id"] != self.consignment_vendor_id
                                  or before["held_for_id"] != self.held_for_id)
            if changed and self.movements.exists():
                # Whose the shelf is decides whose every unit on it is.
                # Changed with stock on it, it would hand the stock over
                # without a single document saying so.
                raise ValidationError(
                    f"Stock has moved through {self.code}; whose it holds cannot change. "
                    "Open another warehouse."
                )
        if self.receives_by_default:
            if not self.is_active:
                raise ValidationError(f"{self.code} is the default receiving warehouse and cannot be made "
                                      "inactive: mark another one as the default first.")
            other = Warehouse.objects.filter(receives_by_default=True).exclude(pk=self.pk).first()
            if other is not None:
                raise ValidationError(f"{other.code} is already the default receiving warehouse: clear it there first.")
        super().save(*args, **kwargs)


class ItemType(models.TextChoices):
    GOODS = "goods", "Goods"
    SERVICE = "service", "Service"


class StockClass(models.TextChoices):
    """What the bank's stock statement groups stock by. Blank is unclassified, and the statement says so."""

    RAW_MATERIAL = "raw_material", "Raw material"
    PACKING = "packing", "Packing material"
    CONSUMABLE = "consumable", "Stores and spares"
    SEMI_FINISHED = "semi_finished", "Semi-finished"
    FINISHED = "finished", "Finished goods"


class Item(Extensible, AuditModel):
    template = models.ForeignKey(
        "ItemTemplate", null=True, blank=True, on_delete=models.PROTECT,
        related_name="variants",
        help_text="The product this is a variant of. Blank for a standalone item, "
                  "which is what everything was before variants existed and what "
                  "most items still are.",
    )
    variant_key = models.CharField(
        max_length=255, blank=True, editable=False,
        help_text="Canonical name for this variant's combination of attribute "
                  "values. Frozen at creation: changing a shirt's colour does not "
                  "change the shirt, it makes it a different product.",
    )
    sku = models.CharField(max_length=64, unique=True)
    gtin = models.CharField(
        max_length=14, null=True, blank=True, unique=True,
        help_text="The GTIN (EAN-13, UPC-A, GTIN-8 or GTIN-14) a customer's barcode carries, where one asks "
                  "for it. Left blank, the item's own code is its barcode. Its check digit is verified.",
    )
    name = models.CharField(max_length=255)
    # O395: what a line of this item is taxed at when it names nothing. A line typed on screen carried no
    # tax at all, because nothing said what an item bears and the picker was too small to use: a rep's
    # order of 2,24,000.00 was confirmed, shipped and invoiced with no GST. The intra-state pair is
    # named here; the party's fiscal position turns it into IGST across a state line, or IGST 0 for an
    # export, as it does for a line that names it.
    @staticmethod
    def taxes_of_the_other_side(taxes, side):
        """
        Why `taxes` cannot be an item's defaults for `side` ("sales" or "purchase"), or "" (O395): a
        purchase-only tax among its sales taxes would be charged to a customer. Asked by the item's
        serializer and by the items import (O467), so neither path is written without it.
        """
        wrong = [tax.code for tax in taxes if tax.scope not in (side, "both")]
        if not wrong:
            return ""
        return (f"{', '.join(wrong)} {'is' if len(wrong) == 1 else 'are'} not taxes on a "
                f"{'sale' if side == 'sales' else 'purchase'}.")

    sales_taxes = models.ManyToManyField(
        "accounting.Tax", blank=True, related_name="+",
        help_text="The taxes a sales line of this item takes when it names none: for a GST good, the "
                  "intra-state pair (CGST and SGST); the customer's fiscal position maps them.",
    )
    purchase_taxes = models.ManyToManyField(
        "accounting.Tax", blank=True, related_name="+",
        help_text="The taxes a purchase line of this item takes when it names none, mapped by the "
                  "vendor's fiscal position as a sale's are by the customer's.",
    )
    hsn_code = models.CharField(
        max_length=8, blank=True,
        help_text="The tariff code tax law classifies this under — HSN for "
                  "goods, SAC for a service. Four, six or eight digits. On "
                  "every GST invoice line and in the HSN summary of the "
                  "return; the rate is still the tax's, not the code's.",
    )
    tcs_section = models.ForeignKey(
        "accounting.TcsSection", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Goods tax is collected at source on when sold (scrap, section 206C(1); 394 from April "
                  "2026): the section names the rate by the day it applies from.")
    description = models.TextField(blank=True)
    item_type = models.CharField(max_length=16, choices=ItemType.choices, default=ItemType.GOODS)
    # db_default too: a row written by a migration's historical model, or
    # anything else that does not know the column, lands as unclassified.
    stock_class = models.CharField(
        max_length=16, choices=StockClass.choices, blank=True, default="", db_default="",
        help_text="How the bank's stock statement groups it: raw material, packing, stores and spares, "
                  "semi-finished or finished. Blank shows on the statement as unclassified.",
    )
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="items")
    track_inventory = models.BooleanField(
        default=True,
        help_text="Services and non-stocked items should be False so they never affect stock levels.",
    )
    costing_method = models.CharField(
        max_length=16, default="average",
        choices=[
            ("average", "Weighted average"),
            ("fifo", "First in, first out"),
            ("standard", "Standard cost"),
            ("specific", "Specific identification"),
        ],
        help_text="How this item's stock is valued. Average needs no layer "
                  "bookkeeping and cannot be gamed by choosing which physical unit "
                  "to ship, which is why it is the default — but a company "
                  "reporting FIFO or running to a standard cannot bolt either on "
                  "later without restating every period.",
    )
    standard_cost = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="What a unit is deemed to cost under standard costing. Changing "
                  "it revalues the stock on hand, which is a posting, so change it "
                  "through set_standard_cost() rather than by assignment.",
    )
    tracking = models.CharField(
        max_length=8, default="none",
        choices=[("none", "Not tracked"), ("lot", "By lot or batch"), ("serial", "By serial number")],
        help_text="Whether each movement of this item must name the batch it came "
                  "from, or the individual unit. Defaults to neither, so nothing "
                  "already in the ledger is retrospectively incomplete.",
    )
    sale_price = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="Default list price, used when no price list covers this item.",
    )
    inventory_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Asset account holding this item's stock value. Falls back to the company default.",
    )
    cogs_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Expense account charged when this item is sold. Falls back to the company default.",
    )
    is_active = models.BooleanField(default=True)
    weight_tolerance_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.50"), db_default=Decimal("0.50"),
        help_text="How far the weighbridge's net may fall short of the invoice or challan weight before the "
                  "shortage is a claim, in per cent of that weight.")

    class Meta:
        ordering = ["sku"]
        constraints = [
            # Two variants of one product with the same combination of
            # values are the same product twice, and every count, price
            # and reservation would then be split between them at random.
            models.UniqueConstraint(
                fields=["template", "variant_key"],
                condition=~Q(variant_key=""),
                name="one_variant_per_combination",
            ),
        ]

    def __str__(self):
        return f"{self.sku} - {self.name}"

    def is_variant(self):
        return self.template_id is not None

    def variant_description(self):
        """"Red, Medium", or empty for a standalone item."""
        return ", ".join(str(row.value.name) for row in self.variant_values.all())

    def siblings(self):
        """The other variants of the same product."""
        if not self.is_variant():
            return Item.objects.none()
        return Item.objects.filter(template=self.template).exclude(pk=self.pk)

    def _check_costing_is_answerable(self):
        """
        Specific identification needs to know which goods left.

        Its entire premise is that each batch keeps its own cost, and an
        untracked item has no batches — so the method would have to guess,
        and a guess here is weighted average wearing another name and
        wrong by exactly the amount the method exists to get right.
        """
        if self.costing_method == "specific" and self.tracking == "none":
            raise ValidationError(
                f"{self.sku} is costed by specific identification, which needs to know "
                "which batch left. Track it by lot or serial number, or cost it "
                "another way."
            )

    def _check_matches_template(self):
        """
        A variant has to agree with its product about the things stock
        arithmetic depends on.

        Counting one variant in litres and another in bottles, or costing
        one FIFO and another at standard, makes the product-level total
        a sum of incompatible numbers — and that total is the only reason
        the template exists.
        """
        if not self.template_id:
            return
        template = self.template
        for field, label in (
            ("uom", "unit of measure"),
            ("tracking", "tracking"),
            ("costing_method", "costing method"),
        ):
            mine, theirs = getattr(self, field), getattr(template, field)
            mine = getattr(mine, "pk", mine)
            theirs = getattr(theirs, "pk", theirs)
            if mine != theirs:
                raise ValidationError(
                    f"{self.sku} is a variant of {template} and must share its "
                    f"{label}."
                )

    def _check_variant_key_frozen(self):
        if not self.pk:
            return
        previous = Item.objects.filter(pk=self.pk).values_list(
            "variant_key", "template_id"
        ).first()
        if previous is None:
            return
        was_key, was_template = previous
        if was_key and self.variant_key != was_key:
            raise ValidationError(
                f"{self.sku} is already a particular variant. Changing which one it "
                "is would rewrite the history of a different product."
            )
        if was_template and self.template_id != was_template:
            raise ValidationError(
                f"{self.sku} already belongs to a product and cannot be moved to "
                "another."
            )

    # How its stock is counted and valued. Every movement already posted
    # was counted in this unit and valued by this method; changed after,
    # on-hand and value are replayed under rules they never happened by.
    # The costing method too (O330): each movement keeps the money it moved, and a switch over stock held would
    # read that money under rules it was not booked by (to standard, a shelf that is not quantity x standard with
    # no variance posted). And tracking (L5): switched on over stock already held it strands that stock, since
    # every movement of a tracked item names a batch and that stock is in none; switched off, the batches it is
    # held in are lost to every movement after.
    COUNTED_AS = (("uom_id", "unit"), ("track_inventory", "whether stock is kept"),
                  ("costing_method", "costing method"), ("tracking", "tracking"))
    # Why tracking in particular, and what is done instead (L5); said after the sentence every frozen field shares.
    TRACKING_IS_FROZEN = (
        " Stock already moved is in no batch if it was not tracked, and in batches every later movement would "
        "drop if it was; the new item is made tracked as you mean, and the stock goes to it by a stock adjustment "
        "off this item and on to that one, each batch named.")

    def _check_counting_frozen(self, held=True):
        """`held` False is the admin form's first look (clean(), outside any transaction): save() asks again, held."""
        if not self.pk:
            return
        # The row held before anything is asked (the review of O330): a first receipt inserting its movement
        # holds a key share on this row, which FOR UPDATE waits for, so the question below sees it; asked
        # unlocked, a switch to FIFO and the first receipt both went through, the receipt booked under average.
        rows = Item.objects.filter(pk=self.pk)
        if held:
            numbering_first()  # a raw row lock, after the company's numbering row (O257)
            rows = rows.select_for_update(no_key=True)
        before = rows.values("inventory_account_id", *(name for name, _ in self.COUNTED_AS)).first()
        if before is None:
            return
        changed = [words for name, words in self.COUNTED_AS if before[name] != getattr(self, name)]
        # And where its value is held, which every entry already posted for
        # it was booked to (CLAUDE.md, mistake 4). Moved with ten on the
        # shelf, the old account kept their 50, writing them off credited
        # the new one 50, and the stock and the books parted by 50 for good.
        # The account in use, whoever names it: blank is the company's.
        if before["inventory_account_id"] != self.inventory_account_id:
            from apps.core.models import Company

            default = Company.get().default_inventory_account_id
            if (before["inventory_account_id"] or default) != (self.inventory_account_id or default):
                changed.append("inventory account")
        if changed and self.movements.exists():
            raise ValidationError(
                f"{self.sku} has stock movements counted and valued as it stands, so its "
                f"{' and '.join(changed)} cannot change. Make a new item and move the stock to it."
                + (self.TRACKING_IS_FROZEN if "tracking" in changed else "")
            )

    def check_cogs_account_if_chosen(self):
        """The cost-of-sales rule, asked when the account is chosen or changed (O347; valuation.check_cogs_account_if_chosen)."""
        from .valuation import check_cogs_account_if_chosen

        check_cogs_account_if_chosen(self)

    def clean(self):
        # The admin's form asks here, so an account the rule refuses is a field error there, not a 500 (O347):
        # the one question save() asks.
        self.check_cogs_account_if_chosen()
        # And what is fixed once stock has moved (O330, L5): save() refuses it for everyone, and raised there
        # alone the admin answered a server error, since Django's admin catches only what a form's clean() says.
        self._check_counting_frozen(held=False)

    def save(self, *args, **kwargs):
        self.check_cogs_account_if_chosen()
        # A save that locks opens its own transaction, and holds the row before anything else is asked (O330):
        # the frozen question here, where clean() asks it too (L5), so the admin's answer is save()'s.
        with transaction.atomic():
            self._check_counting_frozen()
            self._save(*args, **kwargs)

    def _save(self, *args, **kwargs):
        from apps.accounting.gst import validate_hsn

        self._check_costing_is_answerable()
        self._check_matches_template()
        self._check_variant_key_frozen()
        self._check_gtin()
        from .valuation import check_stock_account

        check_stock_account(self.inventory_account)
        self.hsn_code = validate_hsn(self.hsn_code)
        super().save(*args, **kwargs)

    def _check_gtin(self):
        """
        A GTIN is a barcode another firm's scanner reads: one with a wrong
        check digit is a typing slip that would scan as nothing, or as the
        wrong product, so it is refused here; one already another item's
        would make a scan answer two things. Blank is no GTIN (None, which
        the unique index lets any number of items have).
        """
        from .scanning import gtin_refusal

        self.gtin = (self.gtin or "").strip() or None
        if self.gtin is None:
            return
        said = gtin_refusal(self.gtin)
        if said:
            raise ValidationError({"gtin": [said]})
        other = Item.objects.filter(gtin=self.gtin).exclude(pk=self.pk).first()
        if other is not None:
            raise ValidationError({"gtin": [f"GTIN {self.gtin} is already {other.sku}'s."]})

    def on_hand_at(self, warehouse):
        """
        On-hand quantity is derived by summing movements, never stored, so it
        can never drift from the movement ledger that produced it.
        """
        total = self.movements.filter(warehouse=warehouse).aggregate(total=Sum("quantity"))["total"]
        # At the column's four places, as Lot.on_hand_at: SQLite sums through a float, so 1.1 + 2.2 read
        # "3.30000000000000" in a refusal and 0.1 + 0.2 - 0.3 an emptied shelf holding 2.8E-17. A Decimal even
        # when nothing is there (O758): `total or 0` answered int 0, which normalize() fails on.
        return summed_quantity(total)

    def _replay_valuation(self, warehouse=None, before_id=None, as_of=None):
        """
        Walk the movement ledger in order and return (quantity, value) at
        that point, by whichever method this item is costed under.

        Value is derived from the ledger rather than stored as a running
        field, for the same reason on-hand quantity is: a stored figure —
        an average, or a layer table — drifts the moment a movement is
        corrected, and nothing says so. The cost is an O(movements)
        replay, fine at this scale, and would want a periodic valuation
        snapshot at much larger volumes.
        """
        from .costing import replay

        return replay(self, warehouse, before_id, as_of)

    def cost_of_removing(self, warehouse, quantity, lot=None):
        """
        What taking `quantity` off this shelf will take off its value.

        Every outbound path asks this rather than multiplying a rate of
        its own, because under FIFO the units leaving may span layers
        bought at different prices and no single rate multiplies back to
        the right answer. A ledger entry that disagrees with the stock
        ledger by that difference disagrees permanently.

        `lot` is required under specific identification and ignored by
        every other method, which is the honest shape: the others have
        no use for it and that one cannot answer without it.
        """
        from .costing import cost_of_removing

        return cost_of_removing(self, warehouse, quantity, lot=lot)

    def average_cost_at(self, warehouse, before_id=None):
        """
        Weighted average unit cost, optionally as it stood before a movement, at the eight places a movement's
        rate keeps (O328). A rate for reading and pricing: money is the total's share, not this times a quantity.
        """
        quantity, value = self._replay_valuation(warehouse, before_id)
        if quantity <= 0:
            return Decimal("0")
        return (value / quantity).quantize(Decimal("0.00000001"))

    def reserved_at(self, warehouse):
        """How much here is already promised to a document."""
        from .reservations import reserved_at

        return reserved_at(self, warehouse)

    def available_at(self, warehouse):
        """
        On hand, shippable, and not already promised to somebody else.

        Quarantined and in-transit stock is neither missing nor
        available: it is owned, valued, and not on a shelf anybody can
        pick from. Reserved stock is on the shelf and spoken for, which
        for anyone asking "can I promise this?" is the same answer.
        """
        if warehouse.nobody_picks_from():
            return 0
        return self.on_hand_at(warehouse) - self.reserved_at(warehouse)

    def average_cost(self):
        """
        Weighted average across every warehouse: what a unit costs the
        company, whichever shelf it eventually ships from.

        A margin check at quoting time has no warehouse yet, and refusing
        to answer until one is chosen would make the check useless exactly
        when it matters — before the price is agreed.
        """
        return self.average_cost_at(None)

    def stock_value_at(self, warehouse):
        return self._replay_valuation(warehouse)[1].quantize(Decimal("0.01"))

    def valuation_at(self, warehouse, as_of=None):
        """
        (quantity, value) at full precision, unrounded.

        Anything that has to remove exactly what the replay will remove —
        a transfer's receiving leg, matching its despatching leg — needs
        the unrounded number. Rounding to a presentable two places first
        and multiplying back is how the two ends of a move stop agreeing.
        """
        return self._replay_valuation(warehouse, as_of=as_of)

    def to_stock_quantity(self, quantity, uom, on_date=None):
        """
        Restate a document quantity in this item's stocking unit.

        The ledger counts in one unit and one only. Ten cases and a
        hundred and twenty eaches are the same stock, and a ledger that
        holds both numbers as written can answer neither question.

        Within one chain of units the conversion is the units' own. Across
        chains — kilogrammes of a sack counted in pieces, bales of it — it
        is this item's: see `unit_factor`.
        """
        if uom is None:
            return quantity
        if uom.root().pk == self.uom.root().pk:
            return uom.convert_to(quantity, self.uom)
        return quantity * self.unit_factor(uom, on_date)

    def unit_factor(self, uom, on_date=None):
        """
        How many stocking units one `uom` of this item is.

        Across chains there is no general answer — a kilogramme of sacks is
        a different number of sacks for every sack — so it is the item's
        own: a conversion typed for it (a bale of 500), or one derived from
        what the plant specified it as (a sack's weight). Neither known is
        a refusal, not a guess.
        """
        if uom is None or uom.pk == self.uom_id:
            return Decimal("1")
        theirs = uom.root()
        if theirs.pk == self.uom.root().pk:
            return uom.convert_to(Decimal("1"), self.uom)
        for row in self.units.select_related("uom"):
            if row.uom.root().pk == theirs.pk:
                return uom.convert_to(Decimal("1"), row.uom) * row.factor
        on_date = on_date or timezone.localdate()
        for provider in UNIT_PROVIDERS:
            answer = provider(self, theirs, on_date)
            if answer is not None:
                unit, factor = answer
                return uom.convert_to(Decimal("1"), unit) * factor
        raise ValidationError(
            f"{self.sku} is counted in {self.uom}, and {uom} is not the same kind of "
            f"measure: nothing says how many {self.uom} a {uom} of it is. Give it a "
            f"unit conversion for {uom}."
        )

    def check_uom(self, uom):
        """
        Refuse a unit this item cannot be counted in, at the point someone
        types it rather than at the point stock moves.

        By the time a goods receipt posts, the order is confirmed and the
        goods are on the dock; the answer was knowable when the line was
        written.
        """
        if uom is None or uom.pk == self.uom_id:
            return
        self.unit_factor(uom)


# Conversions an app derives from its own records, registered when it
# loads: `fn(item, root_unit, on_date) -> (unit, stock units per unit)`
# or None. Here so inventory asks without importing whoever answers.
UNIT_PROVIDERS = []


def register_unit_provider(provider):
    if provider not in UNIT_PROVIDERS:
        UNIT_PROVIDERS.append(provider)


class ItemUnit(AuditModel):
    """
    One unit this item is also counted in, from another chain: a bale of
    500 sacks, a carton of 40.

    Only where nothing derives it. A sack's weight comes from its
    specification, and a typed copy of it would stay behind when the
    specification changed.
    """

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="units")
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="+")
    factor = models.DecimalField(
        max_digits=18, decimal_places=6,
        help_text="How many of the item's stocking unit one of this unit is.",
    )

    class Meta:
        ordering = ["item", "uom"]
        constraints = [
            models.UniqueConstraint(fields=["item", "uom"], name="one_item_unit_per_uom"),
            models.CheckConstraint(check=Q(factor__gt=0), name="item_unit_factor_positive"),
        ]

    def __str__(self):
        return f"1 {self.uom} of {self.item.sku} = {self.factor} {self.item.uom}"

    def save(self, *args, **kwargs):
        root = self.uom.root()
        if root.pk == self.item.uom.root().pk:
            raise ValidationError(
                f"{self.uom} and {self.item.uom} are one chain already; the units "
                "convert between themselves."
            )
        if self.item.units.exclude(pk=self.pk).filter(
            uom__in=[unit.pk for unit in UnitOfMeasure.objects.all() if unit.root().pk == root.pk]
        ).exists():
            raise ValidationError(
                f"{self.item.sku} already converts to {root}'s chain; two conversions "
                "into one chain would disagree."
            )
        for provider in UNIT_PROVIDERS:
            if provider(self.item, root, timezone.localdate()) is not None:
                raise ValidationError(
                    f"{self.item.sku} is converted to {self.uom} from its own "
                    "specification; a typed figure would stay behind when it changed."
                )
        super().save(*args, **kwargs)


class MovementType(models.TextChoices):
    RECEIPT = "receipt", "Receipt"
    ISSUE = "issue", "Issue"
    TRANSFER_IN = "transfer_in", "Transfer In"
    TRANSFER_OUT = "transfer_out", "Transfer Out"
    ADJUSTMENT = "adjustment", "Adjustment"


def _writer_of(frame):
    """
    The first frame outside Django and this module: who asked for the movement, however it was spelt
    (StockMovement(...).save(), objects.create, get_or_create, item.movements.create, an alias, **fields).
    """
    import django

    django_root = os.path.dirname(django.__file__)
    while frame is not None:
        path = frame.f_code.co_filename
        if path != __file__ and not path.startswith(django_root):
            return path
        frame = frame.f_back
    return ""


# The repository's own code: a writer is a test only by where it sits in here, not by any directory above the
# installation (a plant installed under a folder named tests turned the O326 guard off; the review).
REPOSITORY = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def is_test_source(path):
    path = os.path.abspath(path)
    if not path.startswith(REPOSITORY + os.sep):
        return False
    parts = os.path.relpath(path, REPOSITORY).split(os.sep)
    name = parts[-1]
    return name.startswith("tests") or name.startswith("test_") or "tests" in parts[:-1]


def refuse_a_guess_from_application_code(movement):
    """
    A goods movement whose writer did not say its money (O326). A test's fixture may leave it out and have it
    worked out; application code may not, whatever the spelling, because the worked-out figure is a rate
    multiplied back up, the paisa O269 closed. Checked here, at what save() is given, not at how a call is spelt:
    the static check (audit_invariants, movements_without_their_money) saw two spellings of the six.
    """
    writer = _writer_of(sys._getframe(1))
    if not is_test_source(writer):
        raise ValidationError(
            f"A stock movement of {movement.quantity} {movement.item} was written without its money "
            f"({writer or 'unknown writer'}). Pass value=: what its document booked to the inventory "
            "account, to the paisa."
        )


class StockMovement(AuditModel):
    """
    Append-only ledger of stock changes. On-hand quantity is always a
    derived aggregate of these rows (see Item.on_hand_at) rather than a
    separately stored counter, so the two can never disagree.

    Append-only is enforced, not merely described: `save()` refuses an
    update and `delete()` refuses outright. It was a docstring on its
    own until the valuation fold started depending on it — a fold is
    only safe because a movement, once written, never changes, and a
    silently edited row would make every fold past it wrong with nothing
    left to notice. Corrections are reversing movements.
    """

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="movements")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=16, choices=MovementType.choices)
    uom = models.ForeignKey(
        UnitOfMeasure, on_delete=models.PROTECT, related_name="+",
        help_text="The unit the document spoke in. Required on write; the quantity "
                  "stored alongside it has already been restated in the item's "
                  "stocking unit, so the ledger only ever counts in one unit.",
    )
    document_quantity = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True, editable=False,
        help_text="The quantity as the document wrote it, in `uom`. Kept so a "
                  "movement can be read back against the paperwork that caused it.",
    )
    quantity = models.DecimalField(
        max_digits=18,
        decimal_places=4,  # QUANTITY_PLACES
        help_text="In the item's stocking unit. Positive for inbound movements "
                  "(receipt, transfer_in), negative for outbound.",
    )
    # Eight places, not four. Output costed at 93.84634 a kilo stored as
    # 93.8463, and 4,000 kg of tape went on the shelf 0.16 below what the
    # ledger booked for it - a few paise every run, never reconciling.
    unit_cost = models.DecimalField(
        max_digits=24, decimal_places=8, null=True, blank=True,
        help_text="Cost per unit for this movement; set from the purchase price inbound, "
                  "from the weighted average outbound.",
    )
    # The money, not a rate: O269. The shelf summed eight-place rates and an
    # unrounded average while the ledger booked each document to the paisa,
    # and the two parted by paisas with nothing wrong in any one document.
    value = models.DecimalField(
        max_digits=18, decimal_places=2, editable=False,
        help_text="What this movement put on its shelf (positive) or took off it "
                  "(negative), to the paisa: exactly what its document booked to the "
                  "inventory account. Every valuation sums these; the rate beside it "
                  "is for reading and pricing only.",
    )
    adjusts = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="adjustments",
        help_text="On a value-only movement, the inbound movement whose goods the "
                  "value belongs to. Landed cost knows which receipt it was "
                  "incurred on; under FIFO that decides which layer it raises, and "
                  "spreading it over the shelf instead would misprice everything "
                  "that was already there.",
    )
    value_adjustment = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="Value added to (or taken off) the stock without moving any "
                  "quantity — landed cost, and the remainder a conversion or a "
                  "transfer cannot express in a unit cost. Four places, not two: "
                  "a posted amount is money and rounds to the cent, but this also "
                  "carries what is left when a value is divided by a quantity, and "
                  "rounding that to the cent loses a little on every move.",
    )
    bin = models.ForeignKey(
        "StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="movements",
        help_text="Where in the building. Required when the warehouse says so. "
                  "Valuation ignores it: a bin changes where stock is, not what "
                  "it is worth.",
    )
    lot = models.ForeignKey(
        "Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="movements",
        help_text="Which batch, or which unit. Required when the item is tracked, "
                  "refused when it is not.",
    )
    reference = models.CharField(max_length=64, blank=True, help_text="e.g. PO number, SO number")
    occurred_at = models.DateTimeField()
    booked_on = models.DateField(
        editable=False,
        help_text="The day its document's entry is dated: the day an as-at report counts it on, the ledger's "
                  "day for the same money (O700). occurred_at stays the moment it moved, the order every replay "
                  "priced by. Never after that moment's day, nor a day still to come (O701).",
    )
    notes = models.TextField(blank=True)
    moved_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="arrivals",
        editable=False,
        help_text="On an arrival from another of the company's shelves, the movement that took "
                  "the goods off it: a transfer's hop, a clearance out of inspection, components "
                  "sent to a subcontractor. Recorded by move_stock() as the goods move, so what "
                  "was put on them is followed to where they went (O210).",
    )
    gives_back = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="given_back_by",
        editable=False,
        help_text="On a movement that undoes another, the one it undoes, said by its writer as the goods move: a "
                  "return to stores gives back its issue, a return to the vendor its receipt. What was used is an "
                  "issue less what gave it back, and a give-back is never use (O761).",
    )

    class Meta:
        ordering = ["-occurred_at", "-id"]
        # Reading the stock ledger is reading quantities; what the stock is worth is for whoever keeps or costs it,
        # not the floor (O331).
        permissions = [("view_stock_value", "Can see what stock is worth")]
        indexes = [
            # The newest first, for the list.
            models.Index(fields=["occurred_at", "id"], name="movement_by_time"),
            # One item on one shelf in the order it happened: what every
            # valuation, cost of removal and replay since a fold reads.
            models.Index(fields=["item", "warehouse", "occurred_at", "id"],
                         name="movement_replay"),
        ]

    def __str__(self):
        return f"{self.movement_type} {self.quantity} {self.item.sku} @ {self.warehouse.code}"

    def save(self, *args, **kwargs):
        """
        Restate the movement in the item's stocking unit, here and nowhere
        else.

        `uom` is the unit that BOTH `quantity` and `unit_cost` are given
        in, and it is required on write. Every caller therefore answers
        one question — what unit are my numbers in? — and a caller already
        working in stocking units answers by naming the item's own unit
        rather than by staying silent and being guessed at. A goods
        receipt answers with the order line's unit, because its cost is
        the agreed price per that unit. A delivery answers with the
        stocking unit, because its cost is the weighted average, which is
        a fact this ledger holds per stocking unit.

        Eleven places across purchasing and sales write here. Converting
        at each would be eleven conversions and the twelfth would be
        written without one — the same argument that puts the period lock
        inside JournalEntry.post().

        Total value is held fixed rather than the unit cost being divided
        by the factor. Ten cases at 60 is 600, and 600 over 120 eaches is
        exactly 5; dividing 60 by 12 agrees here and would not for a
        factor that does not divide the price evenly.
        """
        if self._state.adding:
            # A warehouse frozen for a count moves nothing but the count's own differences (O732).
            from .adjustments import refuse_while_frozen

            refuse_while_frozen(self)
            self._check_bin()
            self._check_tracking()
            self._check_on_hand()
            self._check_what_it_gives_back()
            if self.uom_id is None:
                raise ValidationError(
                    f"A stock movement for {self.item} must say which unit its "
                    "quantity is in, even when that is the item's own."
                )
            if self.document_quantity is None:
                self.document_quantity = self.quantity
            gross = self.quantity * (self.unit_cost or Decimal("0"))
            if self.uom_id != self.item.uom_id:
                self.quantity = self.item.to_stock_quantity(
                    self.quantity, self.uom
                ).quantize(Decimal("0.0001"))
                if self.unit_cost is not None:
                    # A hundred cases at 7 is 700, and 700 over 1200 eaches
                    # is 0.58333...: the rate is for reading. The money is
                    # `value`, which no rate has to multiply back to, so
                    # nothing is left over to carry as a residue (O269).
                    self.unit_cost = (
                        (gross / self.quantity).quantize(Decimal("0.00000001"))
                        if self.quantity
                        else Decimal("0")
                    )
            self._settle_money(gross)
            self._settle_day()
        else:
            raise ValidationError(
                f"{self} has already been written. A stock ledger is appended "
                "to, not edited: correct it with a reversing movement."
            )
        with transaction.atomic():
            self._check_the_method_it_was_booked_by()
            super().save(*args, **kwargs)
        self._keep_valuation_foldable()

    def _check_what_it_gives_back(self):
        """A give-back undoes a movement of the same goods the other way: a return to stores is a receipt of what
        an issue took, a return to the vendor an issue of what a receipt brought. Anything else would net the
        wrong item's use, or count a second issue as giving one back."""
        given = self.gives_back
        if given is None:
            return
        if given.item_id != self.item_id or (given.quantity > 0) == (self.quantity > 0) or not given.quantity:
            raise ValidationError(
                f"A movement of {self.quantity} {self.item} cannot give back {given.quantity} {given.item}: it gives "
                "back the same goods, moved the other way.")

    def _check_the_method_it_was_booked_by(self):
        """
        The first movement of an item holds the item's row and reads its costing method again (the review of
        O330). The freeze in Item.save holds the row too, so a switch and a first receipt at once take turns:
        the switch first, and the receipt, worked out under the old method, is refused here; the receipt first,
        and the switch finds its movement. Only the first: once a movement stands the freeze refuses any switch.
        """
        if type(self).objects.filter(item_id=self.item_id).exists():
            return
        numbering_first()  # a raw row lock, after the company's numbering row (O257)
        method = Item.objects.select_for_update(no_key=True).filter(pk=self.item_id).values_list(
            "costing_method", flat=True).first()
        if method is not None and method != self.item.costing_method:
            raise ValidationError(
                f"{self.item}'s costing method changed to {method} while this movement was worked out under "
                f"{self.item.costing_method}; post it again.")

    def _settle_day(self):
        """
        The day this movement counts on in every as-at report: the day its
        document's entry is dated, said by the writer as `booked_on=` (O700).

        The shelf moves at the clock and its entry on the document's day; an
        as-at report that read the clock's day parted from the ledger by every
        document dated back (a write-off of 16.00 dated the 2nd and posted on
        the 3rd read 16.00 apart as at the 2nd). Read by the day booked, the
        as-at shelf is the sum of the same money on the same days as the
        ledger. The replay still walks by occurred_at: that is the order every
        withdrawal was priced in, and a posted figure is never priced again.

        Never after the day it moved, so a fold, which ends at a moment, holds
        nothing an as-at report on or after that moment's day would leave out;
        and never a day still to come (O701): an adjustment dated tomorrow had
        its entry tomorrow and its shelf now. A test's fixture may leave it out
        and count on the day it moved; application code may not.
        """
        moved_on = to_date(self.occurred_at)
        if self.booked_on is None:
            writer = _writer_of(sys._getframe(1))
            if not is_test_source(writer):
                raise ValidationError(
                    f"A stock movement of {self.quantity} {self.item} was written without the day its document "
                    f"booked it ({writer or 'unknown writer'}). Pass booked_on=: the day its entry is dated."
                )
            self.booked_on = moved_on
        self.booked_on = to_date(self.booked_on)
        latest = min(moved_on, timezone.localdate())
        if self.booked_on > latest:
            raise ValidationError(
                f"{self.reference or 'A stock document'} is not dated {self.booked_on:%d-%m-%Y}: stock moves on a day "
                "that has come, and that day has not."
            )

    def _settle_money(self, gross):
        """
        The movement's money, to the paisa (O269).

        Every path in the application says it: `value=`, the figure its
        document booked to the inventory account, and audit_invariants
        names a writer that does not. Left out (a test's fixture), it is
        what the document would have booked: inbound its quantity at its
        rate (at the standard, under that method), outbound what
        cost_of_removing() says, value-only its adjustment.
        """
        from .costing import CostingMethod, cost_of_removing, to_paisa

        if self.quantity == 0 and self.value is None and self.value_adjustment is not None:
            self.value = to_paisa(self.value_adjustment)
        if self.value is None and self.quantity != 0:
            refuse_a_guess_from_application_code(self)
        if self.value is None:
            if self.quantity > 0:
                if self.item.costing_method == CostingMethod.STANDARD:
                    gross = (Decimal("0") if self.warehouse.holds_others_goods()
                             else self.quantity * (self.item.standard_cost or Decimal("0")))
                self.value = to_paisa(gross)
            elif self.quantity < 0:
                self.value = -cost_of_removing(self.item, self.warehouse, -self.quantity, lot=self.lot)
            else:
                self.value = Decimal("0")
            if self.quantity and self.value_adjustment:
                self.value += to_paisa(self.value_adjustment)
        if Decimal(self.value) != to_paisa(self.value):
            raise ValidationError(
                f"A stock movement's money is to the paisa, as its document booked it; "
                f"{self.value} is not."
            )
        self.value = to_paisa(self.value)
        # Money moves with the goods (O327): stock that leaves takes value off the shelf, stock that arrives
        # brings it. A writer that booked a return the wrong way round was otherwise taken as a fact.
        if (self.quantity < 0 < self.value) or (self.value < 0 < self.quantity):
            way = "leaves" if self.quantity < 0 else "arrives"
            raise ValidationError(
                f"Stock that {way} moves its money the same way; {self.quantity} of {self.item} "
                f"cannot move {self.value}."
            )
        if self.quantity == 0:
            if self.value_adjustment is not None and to_paisa(self.value_adjustment) != self.value:
                raise ValidationError(
                    f"A value-only movement moves one figure; {self.value_adjustment} and "
                    f"{self.value} disagree."
                )
            self.value_adjustment = self.value

    def delete(self, *args, **kwargs):
        raise ValidationError(
            f"{self} cannot be deleted. A stock ledger is appended to: reverse "
            "the movement instead, so what happened stays readable."
        )

    def _keep_valuation_foldable(self):
        """
        Throw away a fold this movement would make wrong, and write a new
        one once enough has happened since the last.

        Here because this is the one place every movement is written, the
        same reason the unit conversion and the tracking guard are here.
        Housekeeping on the write path rather than on a read, so a report
        never pays for it and a rolled-back transaction never leaves a
        fold behind.
        """
        from .snapshots import invalidate, maybe_fold

        invalidate(self.item, self.warehouse, self.occurred_at)
        maybe_fold(self.item, self.warehouse, self.pk)


# Stock adjustments and counts live in their own module because they are
# documents with a posting path, not ledger primitives — but Django only
# discovers models that this one pulls in. The import is last so that
# Item, Warehouse and StockMovement are fully defined before adjustments
# imports them back.
    def _check_bin(self):
        """
        A bin must be in this movement's warehouse, must be somewhere
        stock can actually sit, and must hold what is taken out of it.
        """
        if self.bin_id is not None:
            if self.bin.warehouse_id != self.warehouse_id:
                raise ValidationError(
                    f"{self.bin} is not in {self.warehouse}."
                )
            if not self.bin.is_pickable:
                raise ValidationError(
                    f"{self.bin} groups other bins rather than holding stock; name "
                    "one of the places inside it."
                )
            # As the batch is checked below, and here for every writer: a
            # write-off of ten from a bin holding two left it at minus
            # eight, while a transfer out of the same bin was refused.
            if self.quantity < 0 and not self.warehouse.allow_negative_stock:
                there = self.item.movements.filter(bin=self.bin)
                if self.lot_id is not None:
                    there = there.filter(lot=self.lot)
                held = there.aggregate(total=Sum("quantity"))["total"] or Decimal("0")
                wanted = -self.item.to_stock_quantity(self.quantity, self.uom)
                if wanted > held:
                    raise ValidationError(
                        f"Only {format(Decimal(held).normalize(), 'f')} of {self.item} in "
                        f"{self.bin}; cannot move {format(wanted.normalize(), 'f')}."
                    )
        elif self.warehouse.requires_bins and self.quantity != 0:
            # A value-only movement (a revaluation, a new standard) moves money and no goods, so it is in no
            # bin: refused here, publishing a standard for an item held in a binned warehouse was refused
            # (O321).
            raise ValidationError(
                f"{self.warehouse} is binned; this movement must say where in it "
                "the stock is."
            )

    def _check_on_hand(self):
        """
        Stock does not go below nothing unless the warehouse says it may.

        Here, for every writer, as the batch and the bin are checked: the
        documents ask it in their own words first, and the return to
        vendor, which never asked, sent back ten with two on the shelf.
        """
        if self.quantity >= 0:
            return
        from .availability import check_available

        check_available(self.item, self.warehouse,
                        -self.item.to_stock_quantity(self.quantity, self.uom), action="move")

    def _check_tracking(self):
        """
        A tracked item's movement must name its lot, and an untracked
        one's must not.

        Here rather than on each document, for the same reason the unit
        conversion is here: eleven writers, and the twelfth would forget.
        A lot that is merely optional is a lot that is absent exactly
        when somebody needs it.
        """
        tracking = self.item.tracking
        if tracking == "none":
            if self.lot_id is not None:
                raise ValidationError(
                    f"{self.item} is not tracked by lot or serial number, so this "
                    "movement cannot name one."
                )
            return
        if self.lot_id is None:
            raise ValidationError(
                f"{self.item} is tracked by "
                f"{'serial number' if tracking == 'serial' else 'lot'}; this movement "
                "must say which."
            )
        if self.lot.item_id != self.item_id:
            raise ValidationError(f"Lot {self.lot.code} does not belong to {self.item}.")
        if tracking != "serial":
            # A shelf holding a hundred across three batches holds ten of
            # this one. Checking the shelf total and not the batch lets a
            # delivery ship a batch that ran out, and the trail then says
            # a customer received goods that were never there.
            if self.quantity < 0 and not self.warehouse.allow_negative_stock:
                held = self.lot.on_hand_at(self.warehouse)
                wanted = -self.item.to_stock_quantity(self.quantity, self.uom)
                if wanted > held:
                    raise ValidationError(
                        f"Only {format((held + 0).normalize(), 'f')} of batch {self.lot.code} at {self.warehouse}; "
                        f"cannot move {wanted}."
                    )
            return

        # A serial number identifies one unit. Two of it is not a larger
        # quantity of the same thing, it is a contradiction, and the only
        # moment it can be refused is before the movement is written.
        if abs(self.quantity) != 1:
            raise ValidationError(
                f"{self.lot.code} is a serial number, so it moves one unit at a time, "
                f"not {self.quantity}."
            )
        if self.quantity > 0 and self.lot.on_hand_at() > 0:
            raise ValidationError(
                f"Serial number {self.lot.code} is already in stock at "
                f"{self.lot.warehouses()[0][0]}; the same unit cannot arrive twice."
            )
        if self.quantity < 0 and self.lot.on_hand_at(self.warehouse) < 1:
            raise ValidationError(
                f"Serial number {self.lot.code} is not at {self.warehouse}."
            )


@transaction.atomic
def set_standard_cost(item, new_cost, warehouse=None, on_date=None, reason=None):
    """
    Change an item's standard cost and revalue the stock on hand.

    A standard cost is what the books say a unit is worth, so changing
    it changes what the shelf is worth — by definition, immediately, and
    for every unit already there. Assigning the field and walking away
    would leave the inventory account saying one number and the stock
    ledger another, which is the drift this codebase derives everything
    to avoid.

    The revaluation is written as an adjustment, so it reverses the same
    way everything else here does.
    """
    from .adjustments import StockAdjustment, StockAdjustmentLine

    new_cost = Decimal(new_cost)
    if item.costing_method != "standard":
        raise ValidationError(
            f"{item} is not costed at standard, so it has no standard to change."
        )
    if new_cost <= 0:
        raise ValidationError("A standard cost must be positive.")

    on_date = to_date(on_date) or timezone.localdate()
    old_cost = item.standard_cost or Decimal("0")
    warehouses = (
        [warehouse] if warehouse is not None
        else list(Warehouse.objects.filter(movements__item=item).distinct())
    )

    raised = []
    for shelf in warehouses:
        if shelf.holds_others_goods():
            # Not the company's to revalue: changing the standard put a
            # vendor's consignment onto the books at the difference.
            continue
        held = item.on_hand_at(shelf)
        if held == 0:
            continue
        difference = (held * (new_cost - old_cost)).quantize(Decimal("0.0001"))
        if not difference:
            continue
        if reason is None:
            raise ValidationError(
                "Revaluing stock posts to the ledger; say which reason account it "
                "belongs to."
            )
        adjustment = StockAdjustment.objects.create(
            adjustment_date=on_date, warehouse=shelf, reason=reason,
            memo=f"Standard cost of {item} from {old_cost} to {new_cost}",
            from_standard_change=True,
        )
        # Quantity is unchanged; only the value moves. The adjustment line
        # carries it as a value-only movement, which is what
        # value_adjustment already means here.
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, item=item, uom=item.uom,
            quantity=Decimal("0"), revaluation=difference,
            notes=f"{held} on hand revalued by {new_cost - old_cost} each",
        )
        raised.append(adjustment)

    item.standard_cost = new_cost
    super(Item, item).save(update_fields=["standard_cost", "updated_at"])
    for adjustment in raised:
        adjustment.post()
    return raised


from .costing import CostingMethod  # noqa: E402,F401
from .bins import (  # noqa: E402,F401
    StorageBin,
    bins_holding,
    suggest_pick,
    suggest_putaway,
    unbinned,
)
from .variants import (  # noqa: E402,F401
    ItemAttribute,
    ItemAttributeValue,
    ItemTemplate,
    ItemVariantValue,
    variant_key,
)
from .snapshots import (  # noqa: E402,F401
    SNAPSHOT_EVERY,
    StockValuationSnapshot,
)
from .locking import (  # noqa: E402,F401
    StockPosition,
    lock_position,
    lock_positions,
)
from .reports import (  # noqa: E402,F401
    movement_summary,
    negative_stock,
    reconcile_to_ledger,
    slow_moving,
    stock_aging,
    stock_ledger,
    stock_valuation,
)
from .picking import (  # noqa: E402,F401
    pick_list,
    describe_plan,
    plan_issue,
    plan_putaway,
)
from .tracking import (  # noqa: E402,F401
    Lot,
    TrackingMode,
    allocate,
    expiring,
    lots_at,
    traceability,
)
from .adjustments import (  # noqa: E402,F401
    AdjustmentDirection,
    AdjustmentReason,
    StockAdjustment,
    StockAdjustmentLine,
    StockCount,
    StockCountLine,
)
from .reservations import (  # noqa: E402,F401
    StockReservation,
    release_for,
    reserved_at,
)
from .transfers import (  # noqa: E402,F401
    move_stock,
    StockTransfer,
    StockTransferLine,
    StockTransferShortClose,
    StockTransferStep,
    TransferStatus,
)
from .gate import (  # noqa: E402,F401
    GatePass,
    GatePassLine,
    GatePassReturn,
    GateVisit,
    Weighing,
)
from .scanning import ScanKey  # noqa: E402,F401
from .issues import (  # noqa: E402,F401
    Indent,
    IndentLine,
    IndentStatus,
    StoreIssue,
    StoreIssueLine,
    StoreReturn,
    StoreReturnLine,
)
from .packaging import (  # noqa: E402,F401
    PackagingDirection,
    PackagingMovement,
    PackagingType,
)
from .classification import (  # noqa: E402,F401
    ClassificationRun,
    ItemClassification,
)
