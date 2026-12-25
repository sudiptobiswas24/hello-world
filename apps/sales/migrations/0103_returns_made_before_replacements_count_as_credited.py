"""
A customer return made before replacements existed counts as credited (w2-sal, O721).

0102 added Delivery.credited at False, the new meaning: a return taken back without a credit, which may be
replaced. Until then a return credited what was invoiced for its goods by default (create_return's
credit_invoices=True), and which ones did was never written on the return: a credit note's memo reached only
its journal entry, and a draft note's not even that. Left at False, every return already on the books could be
replaced over the new path, and goods already credited sent again, the customer keeping both. So every posted
return standing when this runs is marked credited, the old meaning; one that truly was a replacement is sent
again by a delivery made by hand, as it always was. 0102 and this migration ship together: no return has been
taken back under the new rule before this runs.
"""

from django.db import migrations


def returns_before_count_as_credited(apps, schema_editor):
    Delivery = apps.get_model("sales", "Delivery")
    Delivery.objects.filter(reverses__isnull=False, posted=True, credited=False).update(credited=True)


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0102_returns_wait_for_inspection"),
    ]

    operations = [
        # Not undone: which returns were credited before was never written down, and nothing here guesses it.
        migrations.RunPython(returns_before_count_as_credited, migrations.RunPython.noop),
    ]
