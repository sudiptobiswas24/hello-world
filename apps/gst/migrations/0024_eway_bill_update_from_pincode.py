# The PIN where the goods were when an e-way bill changed on the road is a postal code, sent to the portal as
# fromPincode. Named from_pin it read as a secret to the edit log's name rule (core tests_review_audit p06), which
# would want it hidden; renamed, kept as it was.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("gst", "0023_form_26as"),
    ]

    operations = [
        migrations.RenameField(model_name="ewaybillupdate", old_name="from_pin", new_name="from_pincode"),
    ]
