"""L37: Advance Authorisation and EPCG licences, the obligation rules, imports under a licence, scrip paying duty."""

from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0061_approvalstage_stageapproval_and_more"),
        ("purchasing", "0109_freight_terms_one_list"),
        ("sales", "0113_export_incentives"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Licence",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("advance", "Advance Authorisation"),
                            ("epcg", "EPCG"),
                        ],
                        max_length=8,
                    ),
                ),
                (
                    "number",
                    models.CharField(
                        help_text="The authorisation's ten-digit number.", max_length=10, unique=True
                    ),
                ),
                ("issued_on", models.DateField()),
                (
                    "applied_on",
                    models.DateField(
                        blank=True,
                        help_text="The day the application was filed: exports from it count.",
                        null=True,
                    ),
                ),
                (
                    "port_code",
                    models.CharField(
                        help_text="The port of registration, six characters (INNSA1).",
                        max_length=6,
                    ),
                ),
                (
                    "imports_until",
                    models.DateField(
                        blank=True,
                        help_text="The last day goods may be imported under it, as it states.",
                        null=True,
                    ),
                ),
                (
                    "exempts_igst",
                    models.BooleanField(
                        default=True,
                        help_text="Its exemption covers IGST on the imports as well as basic customs duty.",
                    ),
                ),
                ("export_product", models.CharField(blank=True, max_length=255)),
                (
                    "eo_value",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="Advance Authorisation: the FOB value to export, in rupees.",
                        max_digits=18,
                        null=True,
                    ),
                ),
                (
                    "eo_quantity",
                    models.DecimalField(
                        blank=True,
                        decimal_places=3,
                        help_text="Advance Authorisation: the quantity of the product to export.",
                        max_digits=18,
                        null=True,
                    ),
                ),
                (
                    "import_cif",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="Advance Authorisation: the CIF value of inputs allowed, in rupees.",
                        max_digits=18,
                        null=True,
                    ),
                ),
                (
                    "import_quantity",
                    models.DecimalField(
                        blank=True,
                        decimal_places=3,
                        help_text="Advance Authorisation: the quantity of inputs allowed.",
                        max_digits=18,
                        null=True,
                    ),
                ),
                (
                    "duty_saved_authorised",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="EPCG: the duty saved the licence states, in rupees.",
                        max_digits=18,
                        null=True,
                    ),
                ),
                (
                    "eo_ends",
                    models.DateField(
                        blank=True,
                        help_text="The obligation's last day; blank: as the rule in force on the day of issue has it.",
                    ),
                ),
                (
                    "extension_reference",
                    models.CharField(
                        blank=True,
                        help_text="The DGFT letter that extended the period, if one did.",
                        max_length=64,
                    ),
                ),
                (
                    "multiple",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        editable=False,
                        max_digits=6,
                        null=True,
                    ),
                ),
                (
                    "first_block_ends",
                    models.DateField(blank=True, editable=False, null=True),
                ),
                (
                    "first_block_percent",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        editable=False,
                        max_digits=5,
                        null=True,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[("open", "Open"), ("redeemed", "Redeemed")],
                        default="open",
                        editable=False,
                        max_length=8,
                    ),
                ),
                (
                    "eodc_number",
                    models.CharField(blank=True, editable=False, max_length=32),
                ),
                (
                    "redeemed_on",
                    models.DateField(blank=True, editable=False, null=True),
                ),
                (
                    "reopened_because",
                    models.CharField(blank=True, editable=False, max_length=255),
                ),
            ],
            options={
                "verbose_name": "export licence",
                "ordering": ["eo_ends", "id"],
                "permissions": [
                    ("redeem_licence", "Can redeem or reopen an export licence")
                ],
            },
        ),
        migrations.CreateModel(
            name="LicenceExport",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "fob_inr",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="The FOB in rupees it counts; blank: what the shipping bill has left.",
                        max_digits=18,
                    ),
                ),
                (
                    "quantity",
                    models.DecimalField(
                        blank=True,
                        decimal_places=3,
                        help_text="Advance Authorisation: how much of the product, in its unit.",
                        max_digits=18,
                        null=True,
                    ),
                ),
            ],
            options={
                "verbose_name": "export under a licence",
                "ordering": ["licence", "id"],
            },
        ),
        migrations.CreateModel(
            name="ObligationRule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("advance", "Advance Authorisation"),
                            ("epcg", "EPCG"),
                        ],
                        max_length=8,
                    ),
                ),
                (
                    "valid_from",
                    models.DateField(help_text="Licences issued on or after this day."),
                ),
                (
                    "months",
                    models.PositiveSmallIntegerField(
                        help_text="From the date of issue."
                    ),
                ),
                (
                    "multiple",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="EPCG: the obligation is this many times the duty saved.",
                        max_digits=6,
                        null=True,
                    ),
                ),
                (
                    "first_block_months",
                    models.PositiveSmallIntegerField(
                        blank=True,
                        help_text="EPCG: the first block of the period.",
                        null=True,
                    ),
                ),
                (
                    "first_block_percent",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="EPCG: the share of the obligation due by its end.",
                        max_digits=5,
                        null=True,
                    ),
                ),
                ("citation", models.CharField(max_length=255)),
                (
                    "confirmed",
                    models.BooleanField(
                        default=False,
                        help_text="Confirmed by the accountant or the DGFT consultant.",
                    ),
                ),
            ],
            options={
                "ordering": ["kind", "-valid_from"],
            },
        ),
        migrations.AddField(
            model_name="billofentryline",
            name="bcd_foregone",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("0"), editable=False, max_digits=18
            ),
        ),
        migrations.AddField(
            model_name="billofentryline",
            name="igst_foregone",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("0"), editable=False, max_digits=18
            ),
        ),
        migrations.AddField(
            model_name="billofentryline",
            name="sws_foregone",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("0"), editable=False, max_digits=18
            ),
        ),
        migrations.CreateModel(
            name="BillScripPayment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2, editable=False, max_digits=18
                    ),
                ),
                ("date", models.DateField(editable=False)),
                (
                    "bill",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scrip_payments",
                        to="purchasing.bill",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "duty paid by scrip",
                "verbose_name_plural": "duty paid by scrip",
                "ordering": ["-date", "-id"],
            },
        ),
        migrations.AddField(
            model_name="billscrippayment",
            name="use",
            field=models.OneToOneField(
                editable=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="bill_payment",
                to="sales.scripuse",
            ),
        ),
        migrations.AddField(
            model_name="licence",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="licence",
            name="eo_unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.unitofmeasure",
            ),
        ),
        migrations.AddField(
            model_name="licence",
            name="import_unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.unitofmeasure",
            ),
        ),
        migrations.AddField(
            model_name="licence",
            name="updated_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="billofentry",
            name="licence",
            field=models.ForeignKey(
                blank=True,
                help_text="The Advance Authorisation or EPCG licence the goods clear under, duty foregone (L37).",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="entries",
                to="purchasing.licence",
            ),
        ),
        migrations.AddField(
            model_name="licenceexport",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="licenceexport",
            name="licence",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="exports",
                to="purchasing.licence",
            ),
        ),
        migrations.AddField(
            model_name="licenceexport",
            name="shipping_bill",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="licence_exports",
                to="sales.shippingbill",
            ),
        ),
        migrations.AddField(
            model_name="licenceexport",
            name="updated_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="obligationrule",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="obligationrule",
            name="updated_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="licence",
            name="rule",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="licences",
                to="purchasing.obligationrule",
            ),
        ),
        migrations.AddConstraint(
            model_name="billscrippayment",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)),
                name="bill_scrip_payment_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="licenceexport",
            constraint=models.UniqueConstraint(
                fields=("licence", "shipping_bill"), name="licence_export_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="licenceexport",
            constraint=models.CheckConstraint(
                condition=models.Q(("fob_inr__gt", 0)),
                name="licence_export_fob_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="obligationrule",
            constraint=models.UniqueConstraint(
                fields=("kind", "valid_from"), name="obligation_rule_once_a_day"
            ),
        ),
        migrations.AddConstraint(
            model_name="obligationrule",
            constraint=models.CheckConstraint(
                condition=models.Q(("months__gt", 0)),
                name="obligation_rule_months_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="licence",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("eo_value__isnull", True), ("eo_value__gt", 0), _connector="OR"
                ),
                name="licence_eo_positive",
            ),
        ),
    ]
