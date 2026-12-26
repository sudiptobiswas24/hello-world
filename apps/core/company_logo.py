"""
The company's logo, uploaded once (Settings, Logo and letterhead) and drawn at the head of every page the system
prints, beside the letterhead: every PDF is built by apps.core.documents.render_document, whose one shared head
draws it, so an invoice, a purchase order, a challan and a payslip carry the same logo (audit_invariants:
pdf_built_outside_the_letterhead reports a PDF built anywhere else).

A logo is kept as it was uploaded (shared rule D): another upload is another row and the company names the new
one; taking the logo off leaves the company naming none. A row is never changed or deleted, so a document that
keeps what it was issued with (issuer(): "logo") can name the logo it printed after the company changed it.

Only what reportlab draws and the plant would use: a PNG or a JPEG, up to 1 MB and 4,000 pixels a side, checked by
opening it (Pillow), never by its name or the type the browser claims.
"""

import hashlib
from io import BytesIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

MOST_BYTES = 1024 * 1024
MOST_SIDE = 4000
KINDS = {"PNG": "image/png", "JPEG": "image/jpeg"}
# The box a logo is drawn in at the head of a page, in millimetres: fitted inside it, its shape kept.
BOX_WIDTH, BOX_HEIGHT = 40, 18


class CompanyLogo(models.Model):
    WRITTEN_AFTER = ()  # kept as uploaded (shared rule D)
    CORRECTED_BY = "replaced by uploading another, which the company then names"

    picture = models.BinaryField(editable=False)
    kind = models.CharField(max_length=16, editable=False, help_text="image/png or image/jpeg, as the picture is.")
    width = models.PositiveIntegerField(editable=False, help_text="In pixels.")
    height = models.PositiveIntegerField(editable=False, help_text="In pixels.")
    digest = models.CharField(max_length=64, editable=False, help_text="SHA-256 of the picture.")
    name = models.CharField(max_length=255, blank=True, editable=False, help_text="The file's name as uploaded.")
    uploaded_at = models.DateTimeField(default=timezone.now, editable=False)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)

    class Meta:
        ordering = ["-uploaded_at", "-pk"]
        # Read and changed through the company it belongs to, under the company's own rights.
        default_permissions = ()

    def __str__(self):
        return f"Logo {self.name or self.digest[:8]} ({self.width}x{self.height})"


def read_picture(data):
    """(kind, width, height) of an uploaded picture, or a refusal in words: what reportlab draws, and not huge."""
    from PIL import Image, UnidentifiedImageError

    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValidationError({"logo": ["Choose a picture: a PNG or JPEG file."]})
    if len(data) > MOST_BYTES:
        raise ValidationError({"logo": [f"The picture is {len(data):,} bytes, larger than 1 MB; make it smaller."]})
    try:
        with Image.open(BytesIO(data)) as image:
            kind, (width, height) = image.format, image.size
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError({"logo": ["This is not a PNG or JPEG picture."]}) from None
    if kind not in KINDS:
        raise ValidationError({"logo": [f"A {kind} picture is not printed; a PNG or JPEG is."]})
    if max(width, height) > MOST_SIDE:
        raise ValidationError({"logo": [f"The picture is {width}x{height} pixels, larger than {MOST_SIDE:,} a side."]})
    return KINDS[kind], width, height


def upload(company, data, by=None, name=""):
    """Keep `data` as a new logo and make it the company's: every page printed from now on carries it."""
    from .models import lock_rows

    kind, width, height = read_picture(data)
    with transaction.atomic():
        lock_rows(company)  # held and read again
        logo = CompanyLogo.objects.create(picture=bytes(data), kind=kind, width=width, height=height,
                                          digest=hashlib.sha256(data).hexdigest(), name=str(name)[:255],
                                          uploaded_by=by if getattr(by, "pk", None) else None)
        company.logo = logo
        company.updated_by = by if getattr(by, "pk", None) else company.updated_by
        company.save(update_fields=["logo", "updated_by", "updated_at"])
    return logo


def take_off(company, by=None):
    """The reverse: the company prints without a logo from now on; the logo itself stays on file."""
    from .models import lock_rows

    with transaction.atomic():
        lock_rows(company)  # held and read again
        if company.logo_id is None:
            raise ValidationError("The company has no logo to take off.")
        company.logo = None
        company.updated_by = by if getattr(by, "pk", None) else company.updated_by
        company.save(update_fields=["logo", "updated_by", "updated_at"])
    return company


def fitted(width, height):
    """The size a width x height picture is drawn at, in millimetres: inside the head's box, its shape kept."""
    scale = min(BOX_WIDTH / width, BOX_HEIGHT / height)
    return width * scale, height * scale


def drawing(logo_id):
    """The logo `logo_id` names as reportlab draws it at the head of a page, or None for none."""
    if not logo_id:
        return None
    logo = CompanyLogo.objects.filter(pk=logo_id).only("picture", "width", "height").first()
    if logo is None:
        return None
    from reportlab.lib.units import mm
    from reportlab.platypus import Image

    width, height = fitted(logo.width, logo.height)
    image = Image(BytesIO(bytes(logo.picture)), width=width * mm, height=height * mm)
    image.hAlign = "LEFT"
    return image
