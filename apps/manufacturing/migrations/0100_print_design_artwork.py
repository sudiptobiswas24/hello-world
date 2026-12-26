"""
O822: a print design's approval is read off the customer's artwork in sales, not kept on the design.

The link is added first, then each design approved on itself is linked to its artwork, then the design's own approval
fields go (the autodetector put the removals first; the copy has to read them). A design approved here and printing
exactly one bag is linked to the customer's standing artwork for that bag; where they had none, one is recorded with
a single version, approved on the day and by the person the design said. A standing artwork is linked as it is: its
own latest version decides, which is the point (a design approved here while the customer's v2 waited in sales read
as ready to print). A design printing no bag, or several, cannot be tied to one artwork and is left unlinked, so it
reads as not approved until somebody links it. Either way the approval it carried is written into its notes, so
nothing the design said is lost.
"""

import django.db.models.deletion
from django.db import migrations, models


def approval_to_artwork(apps, schema_editor):
    PrintDesign = apps.get_model("manufacturing", "PrintDesign")
    BagSpecification = apps.get_model("manufacturing", "BagSpecification")
    Artwork = apps.get_model("sales", "Artwork")
    ArtworkVersion = apps.get_model("sales", "ArtworkVersion")
    for design in PrintDesign.objects.filter(approved_on__isnull=False).order_by("pk"):
        by = design.approved_by.name if design.approved_by_id else ""
        said = f"Approved on {design.approved_on:%d %b %Y}" + (f" by {by}" if by else "") + \
               ", as the design recorded before its approval moved to the artwork in sales (O822)."
        design.notes = f"{design.notes}\n{said}".strip()
        bags = sorted(set(BagSpecification.objects.filter(print_design=design).values_list("bag_item_id", flat=True)))
        if len(bags) == 1:
            artwork = Artwork.objects.filter(customer_id=design.customer_id, item_id=bags[0],
                                             is_active=True).order_by("pk").first()
            if artwork is None:
                artwork = Artwork.objects.create(customer_id=design.customer_id, item_id=bags[0],
                                                 title=design.name[:200], created_by_id=design.created_by_id,
                                                 updated_by_id=design.updated_by_id)
                ArtworkVersion.objects.create(
                    artwork=artwork, number=1, changes=f"The artwork of print design {design.code}, approved on it.",
                    file_reference=design.artwork_reference[:255], status="approved",
                    sent_on=design.approved_on, decided_on=design.approved_on, decided_by=by[:128],
                    decision_note="Recorded from the print design (O822).", created_by_id=design.created_by_id,
                    updated_by_id=design.updated_by_id)
            design.artwork = artwork
        design.save(update_fields=["notes", "artwork"])


class Migration(migrations.Migration):

    dependencies = [
        ("manufacturing", "0099_photo_checks"),
        ("sales", "0110_credit_note_names_its_return"),
    ]

    operations = [
        migrations.AddField(
            model_name="printdesign",
            name="artwork",
            field=models.ForeignKey(
                blank=True,
                help_text="The customer's artwork in sales: its latest version sent to them, approved, is what lets this design be printed.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="print_designs",
                to="sales.artwork",
            ),
        ),
        migrations.RunPython(approval_to_artwork, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="printdesign",
            name="approved_by",
        ),
        migrations.RemoveField(
            model_name="printdesign",
            name="approved_on",
        ),
    ]
