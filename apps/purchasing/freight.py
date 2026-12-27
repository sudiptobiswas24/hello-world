"""
A transporter's freight bill matched to the deliveries it charges for, so
a delivery is charged for once and those not yet charged can be listed.

A charge made in error is taken back the way a posted bill is corrected: a
debit note on the freight bill naming the delivery (FreightRelease). Once the
note posts, the delivery is charged for nowhere, reads as unbilled again, and
may be carried on the bill that owes it. Whether a delivery is charged for is
read from its charges and their releases, never kept as a flag.
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Exists, OuterRef

from apps.core.models import AuditModel, lock_rows
from apps.sales.freight import CUSTOMER_PAYS_THE_TRANSPORTER, borne_by_the_plant


class FreightDelivery(AuditModel):
    bill = models.ForeignKey("purchasing.Bill", on_delete=models.CASCADE, related_name="carried")
    # Charged on one bill at a time (standing_charge): charged twice, freight is paid twice. A charge taken back by a
    # posted debit note stands no more, and the delivery may be charged again on the bill that owes it. The reverse
    # name is the one the delivery list's filter reads (sales: freight_charge__isnull, "ever charged").
    delivery = models.ForeignKey("sales.Delivery", on_delete=models.PROTECT, related_name="freight_charge")

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.delivery} on {self.bill}"


class FreightRelease(AuditModel):
    """A debit note on a freight bill taking back what it charged for one delivery, from the day the note posts."""

    debit_note = models.ForeignKey("purchasing.Bill", on_delete=models.CASCADE, related_name="released",
                                   editable=False)
    charge = models.OneToOneField(FreightDelivery, on_delete=models.PROTECT, related_name="release", editable=False)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.charge.delivery} taken back on {self.debit_note}"


def standing(charges):
    """The charges no posted debit note has taken back."""
    return charges.exclude(release__debit_note__posted=True)


def standing_charge(delivery):
    """The one charge for `delivery` that stands, or None."""
    return standing(FreightDelivery.objects.filter(delivery=delivery)).select_related("bill").order_by("pk").first()


def refuse_changing_a_posted_bill(bill, doing):
    """
    What a freight bill charges for is part of it: posted, it is immutable, and a delivery is neither added
    to it nor taken off (O723). The correction is the reversal: a debit note on the bill naming the delivery it
    charged in error. Asked of both directions, carry and uncarry, under the bill's lock, held after the delivery's.
    """
    lock_rows(bill)
    if bill.posted:
        raise ValidationError(
            f"{bill.number or bill} is posted: what it charges for stands, so no delivery is {doing} it. "
            "For a charge made in error, raise a debit note on it naming the delivery: once the note posts, the "
            "delivery may be carried on the bill that owes it.")


def carry(bill, delivery):
    with transaction.atomic():
        lock_rows(delivery)
        refuse_changing_a_posted_bill(bill, "added to")
        if not delivery.posted or delivery.reverses_id:
            raise ValidationError("Only a posted delivery out is carried and charged for.")
        if bill.is_debit_note():
            raise ValidationError("A debit note corrects the freight bill; name the deliveries on the bill.")
        if delivery.transporter_id and delivery.transporter_id != bill.vendor_id:
            raise ValidationError(f"{delivery.number} went with {delivery.transporter}, not {bill.vendor}.")
        order = delivery.sales_order
        if not borne_by_the_plant(order.freight_terms):
            # O832: the customer pays the transporter (or collected): carried here, the plant paid it as well.
            raise ValidationError(
                f"{delivery.number} went on {order.number}'s "
                f"{order.get_freight_terms_display().split(':')[0].lower()} terms: the "
                "customer pays the transporter, so it is not carried on the plant's freight bill.")
        taken = standing_charge(delivery)
        if taken:
            waiting = FreightRelease.objects.filter(charge=taken).select_related("debit_note").first()
            raise ValidationError(
                f"{delivery.number} is charged for on {taken.bill.number or 'another bill'} already"
                + (f", until {waiting.debit_note.number or 'the debit note taking it back'} posts." if waiting
                   else "."))
        return FreightDelivery.objects.create(bill=bill, delivery=delivery)


def uncarry(bill, delivery):
    """Take a delivery off a freight bill it was charged for on; refused where it was not."""
    with transaction.atomic():
        lock_rows(delivery)
        refuse_changing_a_posted_bill(bill, "taken off")
        gone, _ = FreightDelivery.objects.filter(bill=bill, delivery=delivery).delete()
        if not gone:
            raise ValidationError({"delivery": f"{delivery.number} is not on this bill."})


def release(debit_note, delivery):
    """
    Name `delivery` on a draft debit note of the freight bill that charges for it: the charge is taken back when
    the note posts. The note must correct that very bill, and a charge is taken back once.
    """
    with transaction.atomic():
        lock_rows(delivery)
        refuse_changing_a_posted_bill(debit_note, "named on")
        if not debit_note.is_debit_note():
            raise ValidationError("A charge is taken back on a debit note of the freight bill that made it.")
        charge = standing_charge(delivery)
        if charge is None or charge.bill_id != debit_note.debits_id:
            raise ValidationError({"delivery": f"{delivery.number} is not charged for on "
                                               f"{debit_note.debits.number or 'the bill this note corrects'}."})
        waiting = FreightRelease.objects.filter(charge=charge).select_related("debit_note").first()
        if waiting:
            raise ValidationError({"delivery": f"{delivery.number} is taken back on "
                                               f"{waiting.debit_note.number or 'another debit note'} already."})
        return FreightRelease.objects.create(debit_note=debit_note, charge=charge)


def unrelease(debit_note, delivery):
    """Take a delivery off a draft debit note that named it: its charge stands again. Posted, the note stands."""
    with transaction.atomic():
        lock_rows(delivery)
        refuse_changing_a_posted_bill(debit_note, "taken off")
        gone, _ = FreightRelease.objects.filter(debit_note=debit_note, charge__delivery=delivery).delete()
        if not gone:
            raise ValidationError({"delivery": f"{delivery.number} is not named on this note."})


def refuse_releases_off_their_bill(debit_note):
    """
    Asked as a debit note posts: each delivery it names is charged for on the bill it corrects. A draft's bill can
    change after it named one (the edit path), and the note would then take back a charge on another bill.
    """
    for row in FreightRelease.objects.filter(debit_note=debit_note).select_related("charge__bill",
                                                                                     "charge__delivery"):
        if row.charge.bill_id != debit_note.debits_id:
            raise ValidationError(
                f"{debit_note.number or 'This note'} names {row.charge.delivery.number}, charged for on "
                f"{row.charge.bill.number}, not on the bill it corrects: take it off the note first.")


def take_back_the_rest_of_a_bill_debited_whole(debit_note):
    """
    Asked as a debit note posts, after its names are checked: a note that leaves its bill at nothing (debited whole,
    at once or by its last note) takes back every delivery the bill still charges, named or not. A bill that charges
    nothing charges for no delivery; left charged, each was barred from the bill that owes it for ever (review of
    O723, the probe's whole-bill note). A charge a draft note named moves to this one: that draft has nothing left
    to debit. Recorded as the note posts, the fact of what it took back, never worked out again later.
    """
    bill = debit_note.debits
    if bill is None or bill.total() - bill.amount_debited() - debit_note.total() > 0:
        return
    for charge in standing(FreightDelivery.objects.filter(bill=bill)).select_related("delivery"):
        named = FreightRelease.objects.filter(charge=charge).first()
        if named is None:
            FreightRelease.objects.create(debit_note=debit_note, charge=charge)
        elif named.debit_note_id != debit_note.pk:
            named.debit_note = debit_note
            named.save(update_fields=["debit_note", "updated_at"])


def unbilled_freight(transporter=None, search=""):
    """Posted deliveries out, with a transporter, that no freight bill charges for now and whose freight is the plant's."""
    from apps.sales.models import Delivery

    charged = standing(FreightDelivery.objects.filter(delivery=OuterRef("pk")))
    # Sent ex works or to pay, the customer pays the transporter: never the plant's to bill (O832).
    rows = Delivery.objects.filter(posted=True, reverses__isnull=True, transporter__isnull=False).filter(
        ~Exists(charged)).exclude(sales_order__freight_terms__in=CUSTOMER_PAYS_THE_TRANSPORTER).select_related(
        "transporter", "sales_order__customer")
    if transporter is not None:
        rows = rows.filter(transporter=transporter)
    if search:
        rows = rows.filter(models.Q(number__icontains=search) | models.Q(lr_number__icontains=search))
    # `id` and `customer_name` as a list of deliveries names them: the freight bill's picker reads this.
    return [{"id": row.pk, "delivery": row.pk, "number": row.number, "date": row.delivery_date,
             "transporter": row.transporter.name, "transporter_id": row.transporter_id,
             "customer": row.sales_order.customer.name, "customer_name": row.sales_order.customer.name,
             "lr_number": row.lr_number, "vehicle_number": row.vehicle_number}
            for row in rows.order_by("delivery_date", "pk")]
