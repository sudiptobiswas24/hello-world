"""
The rights added to setup_roles.SECOND_FACTOR since 0038, on file from the
first migrate as 0038's are (review F3, F10): confirming where a party's or
an employee's money goes (g98, g101), approving an order past the spend
policy (g98) and a stock adjustment past the company's limit (g105). Until
this, a database migrated and not yet given setup_roles signed a holder of
one of them in on a password alone, because 0038's rows made the table
non-empty and the fallback to the setup's list never ran.

The list as it stood when written; a right added to SECOND_FACTOR later
needs a migration of its own (tests_second_factor checks every one is on
file from a migration).
"""

from django.db import migrations

GUARDED = [
    ("core", "partybankaccount", "confirm_partybankaccount",
     "Can confirm a party's bank account that somebody else entered or changed"),
    ("purchasing", "purchaseorder", "approve_purchaseorder", "Can approve orders that breach the spend policy"),
    ("hr", "employeepaydetails", "confirm_employeepaydetails",
     "Can confirm an employee's bank account that somebody else entered or changed"),
    ("inventory", "stockadjustment", "approve_stockadjustment",
     "Can approve a stock adjustment or count moving more than the company's limit"),
]


def seed(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    GuardedRight = apps.get_model("core", "GuardedRight")
    for app_label, model, codename, name in GUARDED:
        kind, _ = ContentType.objects.get_or_create(app_label=app_label, model=model)
        permission, _ = Permission.objects.get_or_create(content_type=kind, codename=codename,
                                                         defaults={"name": name})
        GuardedRight.objects.get_or_create(permission=permission)


def unseed(apps, schema_editor):
    GuardedRight = apps.get_model("core", "GuardedRight")
    for app_label, _model, codename, _name in GUARDED:
        GuardedRight.objects.filter(permission__content_type__app_label=app_label,
                                    permission__codename=codename).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0054_downtime_books"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
