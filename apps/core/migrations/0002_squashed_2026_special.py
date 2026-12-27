"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The company's one numbering row (O257, from core 0042): post_migrate makes it after a migrate command, and this
  makes it where none is sent (a MigrationExecutor in a test, load_demo).
- The rights that need a second factor, on file from the first migrate (review F3, F10; core 0038 and 0055), not
  only once setup_roles has run: a database migrated and not yet set up signed a Controller in on a password alone
  until they were. All of setup_roles.SECOND_FACTOR: a part would make the table non-empty and switch off the
  fallback to the setup's list (g124). A permission not made yet is made under the name Django gives it, so the
  post-migrate step finds it and makes no second one. A right added to SECOND_FACTOR later needs a migration of its
  own with its own GUARDED (tests_second_factor checks every one is on file from a migration).
"""

from django.db import migrations

GUARDED = [
    ("accounting", "payment", "post_payment", "Can post and void payments"),
    ("hr", "expenseclaim", "pay_expenseclaim", "Can pay an approved expense claim"),
    ("core", "partybankaccount", "add_partybankaccount", "Can add party bank account"),
    ("core", "partybankaccount", "change_partybankaccount", "Can change party bank account"),
    ("hr", "employeepaydetails", "add_employeepaydetails", "Can add employee pay details"),
    ("hr", "employeepaydetails", "change_employeepaydetails", "Can change employee pay details"),
    ("hr", "salarytransferfile", "add_salarytransferfile", "Can add salary transfer file"),
    ("hr", "salaryadvance", "add_salaryadvance", "Can add salary advance"),
    ("purchasing", "vendorprofile", "hold_vendor_payments", "Can hold or release a vendor's payments"),
    ("hr", "payslip", "view_payslip", "Can view payslip"),
    ("hr", "employeepaydetails", "view_employeepaydetails", "Can view employee pay details"),
    ("auth", "user", "change_user", "Can change user"),
    ("auth", "user", "add_user", "Can add user"),
    ("core", "partybankaccount", "confirm_partybankaccount",
     "Can confirm a party's bank account that somebody else entered or changed"),
    ("purchasing", "purchaseorder", "approve_purchaseorder", "Can approve orders that breach the spend policy"),
    ("hr", "employeepaydetails", "confirm_employeepaydetails",
     "Can confirm an employee's bank account that somebody else entered or changed"),
    ("inventory", "stockadjustment", "approve_stockadjustment",
     "Can approve a stock adjustment or count moving more than the company's limit"),
]


def make_the_row(apps, schema_editor):
    apps.get_model("core", "DocumentNumbering").objects.get_or_create(pk=1)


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
    replaces = [
        ("core", "0038_guarded_rights_seeded"),
        ("core", "0042_documentnumbering"),
        ("core", "0055_guarded_rights_added"),
    ]

    dependencies = [
        ("core", "0001_squashed_2026"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(make_the_row, migrations.RunPython.noop),
        migrations.RunPython(seed, unseed),
    ]
