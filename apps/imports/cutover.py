"""
The rest of the old system, at go-live: what the plant makes (its tape,
fabric, bag, film and liner specifications, each building its bill of
materials and inspection plan as it is saved), the order book (open sales
and purchase orders, confirmed as they come in), the asset register with
what was already depreciated, salary structures, and the prices agreed
with customers and vendors.

Same rules as importer.py: every row goes through the model, a file is
kept whole or not at all, and a dry run says what would happen. A
specification's columns are its model's fields, read off the model, so
the template and the record cannot drift apart.
"""

import calendar
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction

from apps.core.models import lock_rows

from .base import (RowError, by_code, clean, codes, date, decimal, once_only, rated_on, required, saved,
                   taxes_named, whole_number, yes_no)

SPEC_MODELS = {
    "tape_specs": ("manufacturing", "TapeSpecification"),
    "fabric_specs": ("manufacturing", "FabricSpecification"),
    "bag_specs": ("manufacturing", "BagSpecification"),
    "film_specs": ("manufacturing", "FilmSpecification"),
    "liner_specs": ("manufacturing", "LinerSpecification"),
}
# Written by the system as the specification is saved, or not at import.
NOT_COLUMNS = {"bom", "inspection_plan", "is_active"}

ABSENT = object()


def spec_model(kind):
    from django.apps import apps

    return apps.get_model(*SPEC_MODELS[kind])


def _spec_fields(model):
    """The code and name first, the dated window last, the rest as the model declares them."""
    order = {"code": 0, "name": 1, "valid_from": 3, "valid_to": 3}
    fields = [f for f in model._meta.fields if f.editable and not f.primary_key and f.name not in NOT_COLUMNS]
    return sorted(fields, key=lambda f: order.get(f.name, 2))


def cutover_columns(kind):
    if kind in SPEC_MODELS:
        return [f.name for f in _spec_fields(spec_model(kind))]
    return COLUMNS[kind]


def _cell(row, field):
    """One cell read as its field wants it, or ABSENT when empty and allowed to be."""
    column = field.name
    value = row.get(column, "")
    if value == "":
        if field.null or field.blank or field.has_default():
            return ABSENT
        raise RowError(column, "is required.")
    if isinstance(field, models.ForeignKey):
        target = field.remote_field.model
        key = "sku" if target._meta.label == "inventory.Item" else "code"
        found = target.objects.filter(**{key: value}).first()
        if found is None:
            raise RowError(column, f"no {target._meta.verbose_name} {value!r}.")
        return found
    if isinstance(field, models.BooleanField):
        return yes_no(row, column, bool(field.get_default()))
    if isinstance(field, models.DecimalField):
        return decimal(row, column, places=field.decimal_places, required_=True)
    if isinstance(field, models.IntegerField):  # the positive kinds too
        return whole_number(row, column, required_=True)
    if isinstance(field, models.DateField):
        return date(row, column)
    if field.choices:
        keys = [str(key) for key, _ in field.choices]
        if value.lower() not in keys:
            raise RowError(column, f"{value!r} is not one of {', '.join(keys)}.")
        return value.lower()
    return value


def _spec(kind):
    def handler(row, options):
        model = spec_model(kind)
        code = required(row, "code")
        if model.objects.filter(code=code).exists():
            raise RowError("code", f"{code!r} already exists.")
        instance = model()
        for field in _spec_fields(model):
            value = _cell(row, field)
            if value is not ABSENT:
                setattr(instance, field.name, value)
        clean(instance)
        instance.save()  # builds the bill of materials and the inspection plan

    return handler


# -- the order book ------------------------------------------------------


def _open_orders(side, receiving=False):
    """
    Open orders, one per party and reference across their rows, confirmed once all are in. `receiving` (the
    open_receipts kind, O696): each row also says what of its line the old system had received and not been billed
    for (`received`, on `received_on`), and once the orders are confirmed those quantities come in on an opening
    receipt of each order and day, which books them to GRNI for the bills to clear and moves no stock.
    """

    def handler(rows, report, options):
        from apps.core.models import Currency, Party, PaymentTerms, UnitOfMeasure
        from apps.inventory.models import Item, Warehouse

        if side == "sales":
            from apps.sales.models import SalesOrder as Order
            from apps.sales.models import SalesOrderLine as Line

            who, when = "customer", "delivery_date"
        else:
            from apps.purchasing.models import PurchaseOrder as Order
            from apps.purchasing.models import PurchaseOrderLine as Line

            who, when = "vendor", "expected_date"
        orders = {}  # (party, reference) -> (first row, order)
        receiving_rows = []  # (row number, row, order, line, received, received on)
        for number, row in rows:
            try:
                with transaction.atomic():
                    party = by_code(Party, row, who, role_assignments__role=who)
                    # The old order's number is kept as the order's old_number, not its reference (O713): on a
                    # sales order the reference is the customer's own PO, printed on every invoice as theirs, and on
                    # a purchase order the vendor's. Those come in from their own columns, read off the first row.
                    old_number = required(row, "reference")
                    key = (party.pk, old_number)
                    if key not in orders:
                        once_only(f"{party.code}'s order {old_number!r}",
                                  Order.objects.filter(**{who: party, "old_number": old_number}).order_by("pk"),
                                  "Cancel it to bring a corrected order in under another reference.",
                                  column="reference")
                        order = Order(**{who: party}, order_date=date(row, "date"), old_number=old_number,
                                      currency=by_code(Currency, row, "currency", required_=False)
                                      or party.default_currency)
                        if side == "sales":
                            order.payment_terms = (by_code(PaymentTerms, row, "payment_terms", required_=False)
                                                   or party.payment_terms)
                            order.reference = row.get("customer_po", "")
                            order.customer_po_date = date(row, "customer_po_date", required_=False)
                            theirs = {"reference": "customer_po", "customer_po_date": "customer_po_date"}
                        else:
                            order.reference = row.get("vendor_reference", "")
                            theirs = {"reference": "vendor_reference"}
                        clean(order, {"order_date": "date", "old_number": "reference", **theirs})
                        rated_on(order.currency, order.order_date, column="currency")
                        order.save()
                        orders[key] = (number, order)
                    order = orders[key][1]
                    item = by_code(Item, row, "sku", field_name="sku")
                    quantity = decimal(row, "quantity", places=4, required_=True)
                    if quantity <= 0:
                        raise RowError("quantity", "must be above nothing: what is still to come.")
                    price = decimal(row, "unit_price", places=4, required_=True)
                    if price < 0:
                        raise RowError("unit_price", "cannot be below nothing.")
                    line = Line(order=order, item=item, quantity=quantity, unit_price=price,
                                uom=by_code(UnitOfMeasure, row, "uom", required_=False) or item.uom,
                                description=row.get("description", "")[:255],
                                warehouse=by_code(Warehouse, row, "warehouse", required_=False))
                    setattr(line, when, date(row, when, required_=False))
                    clean(line, {when: when})
                    # The taxes column (O462): blank takes the item's taxes, as a line typed on screen does;
                    # "none" says the line bears none on purpose (an exempt party, an unregistered vendor);
                    # codes name the taxes themselves. Read before the save, which takes the defaults.
                    wanted = codes(row, "taxes")
                    if [code.lower() for code in wanted] == ["none"]:
                        line.given_taxes = []
                    elif wanted:
                        line.given_taxes = taxes_named(row, "taxes")
                    line.save()
                    if receiving:
                        received = _received(row, line, options)
                        if received:
                            receiving_rows.append((number, row, order, line, *received))
                    report.created += 1
            except RowError as error:
                report.refuse(number, error.column, error.message)
            except ValidationError as error:
                report.refuse(number, "", " ".join(error.messages))
        if report.errors:
            return
        # Every order, then every customer, in key order, before the first is confirmed: one
        # transaction confirms them all, and each confirmation takes its order and then its
        # customer, so the second order was taken after the first customer (the lock order).
        lock_rows(*(order for _, order in orders.values()), refresh=False)
        lock_rows(*{order.customer_id: order.customer for _, order in orders.values()
                    if getattr(order, "customer_id", None)}.values(), refresh=False)
        for number, order in orders.values():
            try:
                with transaction.atomic():
                    order.confirm()
            except ValidationError as error:
                report.refuse(number, "", f"{order.reference}: " + " ".join(error.messages))
        if receiving and not report.errors:
            _receive_opening(receiving_rows, report, options)

    return handler


def _received(row, line, options):
    """(quantity, day) of a row of open_receipts the old system had received and not billed, or None (O696)."""
    from .importer import opening_position

    received = decimal(row, "received", places=4)
    if not received:
        return None
    if received < 0:
        raise RowError("received", "cannot be below nothing.")
    if received > line.quantity:
        raise RowError("received", f"{received} is more than the {line.quantity} the row leaves open on the order.")
    if line.warehouse_id is None:
        raise RowError("warehouse", "goods received stand in a warehouse: name the one they are in.")
    on = date(row, "received_on")
    # On or before the day the books opened, or the goods came in the new books: the one check, asked of the row
    # and said beside the column that gave the day.
    try:
        opening_position("open_receipts", options, dated=on)
    except RowError as error:
        raise RowError("received_on", error.message) from None
    # Asked here, with every other row's refusal, not when the receipts post after the orders are confirmed: the
    # goods may have come before the order was raised, on a day before any rate its own day had (O714).
    rated_on(line.order.currency, on)
    return received, on


def _receive_opening(receiving_rows, report, options):
    """One opening receipt for each order, day and receipt reference, posted (GoodsReceipt._post_opening)."""
    from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine

    receipts = {}
    for number, row, order, line, received, on in receiving_rows:
        key = (order.pk, on, row.get("receipt", ""))
        if key not in receipts:
            receipts[key] = (number, row, GoodsReceipt.objects.create(
                purchase_order=order, receipt_date=on, reference=row.get("receipt", "")[:64],
                is_opening_balance=True))
        GoodsReceiptLine.objects.create(receipt=receipts[key][2], order_line=line, warehouse=line.warehouse,
                                        quantity_received=received)
    for number, row, receipt in receipts.values():
        try:
            with transaction.atomic():
                receipt.post(by=options.get("by"))
                # The rate the old books held it at, when the file says (an exit export always does), as an open
                # bill's: refused, naming both, rather than read and dropped.
                booked = decimal(row, "exchange_rate", places=8)
                if booked is not None and booked != (receipt.exchange_rate or Decimal("1")):
                    raise RowError("exchange_rate", f"the old books held it at {booked}; it posts at "
                                                    f"{receipt.exchange_rate}, the rate on {receipt.receipt_date}. "
                                                    "Enter that day's rate first, or correct the row.")
        except RowError as error:
            report.refuse(number, error.column, error.message)
        except ValidationError as error:
            report.refuse(number, "", f"{receipt.purchase_order.reference}: " + " ".join(error.messages))


# -- the asset register ---------------------------------------------------


def _month_end(day):
    return datetime.date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


def _fixed_asset(row, options):
    """
    An asset already in service, with what the old system had depreciated
    by the go-live date, the day the books opened. Put into service, it
    posts its own opening balance (cost, and what was depreciated), so the
    opening-balance import refuses its accounts; the months after are
    this system's.
    """
    from apps.assets.models import AssetCategory, FixedAsset
    from apps.core.models import Party

    # The day the books opened, as accounting keeps it (importer.opening_position, asked by run()).
    on = options["opened_on"]
    category = by_code(AssetCategory, row, "category")
    name = required(row, "name")
    if FixedAsset.objects.filter(name=name, category=category).exists():
        raise RowError("name", f"{category.code} already has an asset {name!r}.")
    cost = decimal(row, "cost", places=2, required_=True)
    # Blank, the category's residual (5% of cost under Schedule II), as an asset typed in takes it; 0 typed stays 0.
    salvage = decimal(row, "salvage_value", places=2)
    if salvage is None:
        salvage = category.residual_for(cost)
    taken = decimal(row, "depreciated_to_date", places=2) or Decimal("0")
    if taken < 0:
        raise RowError("depreciated_to_date", "cannot be below nothing.")
    if taken > cost - salvage:
        raise RowError("depreciated_to_date", f"{taken} is more than the {cost - salvage} there is to depreciate.")
    acquired = date(row, "acquisition_date")
    in_service = date(row, "in_service_date", required_=False) or acquired
    if in_service > on:
        raise RowError("in_service_date", f"{in_service:%d-%m-%Y} is after the go-live date; register it as new instead.")
    asset = FixedAsset(
        name=name, category=category,
        vendor=by_code(Party, row, "vendor", required_=False, role_assignments__role="vendor"),
        acquisition_date=acquired, in_service_date=in_service, cost=cost, salvage_value=salvage,
        life_months=whole_number(row, "life_months") or category.default_life_months,
        depreciated_before=on, opening_depreciation=taken,
        **_stands_on(row),
    )
    clean(asset, {"acquisition_date": "acquisition_date", "in_service_date": "in_service_date"})
    asset.save()
    asset.place_in_service(in_service)


def _stands_on(row):
    """
    What the asset stands on as the old system kept it from the day it went into service (FixedAsset.STANDS_ON):
    its method, its two accounts by code and its tax block by code. A blank cell, or a file without the column,
    leaves it to its category's as the asset goes into service (FixedAsset.save), as before O703. Read from the
    category instead, an asset whose category had moved since came back on the category's new method and accounts.
    """
    from apps.assets.models import STANDS_ON_ACCOUNTS, FixedAsset, account_refusal

    kept = {}
    for name in FixedAsset.STANDS_ON:
        value = _cell(row, FixedAsset._meta.get_field(name))  # a choice, or a code that must exist
        if value is ABSENT:
            continue
        refusal = account_refusal(name, value) if name in STANDS_ON_ACCOUNTS else ""
        if refusal:
            raise RowError(name, refusal)
        kept[name] = value
    return kept


# -- pay and prices ------------------------------------------------------


def _compensation(row, options):
    from apps.hr.models import Employee
    from apps.hr.payroll import EmployeeCompensation, PayComponent

    employee = by_code(Employee, row, "employee_number", field_name="employee_number")
    component = by_code(PayComponent, row, "component")
    amount = decimal(row, "amount", places=2, required_=True)
    if amount < 0:
        raise RowError("amount", "cannot be below nothing.")
    since = date(row, "effective_from")
    if EmployeeCompensation.objects.filter(employee=employee, component=component, effective_from=since).exists():
        raise RowError("component", f"{employee.employee_number} already has {component.code} from {since:%d-%m-%Y}.")
    pay = EmployeeCompensation(employee=employee, component=component, amount=amount, effective_from=since,
                               effective_to=date(row, "effective_to", required_=False),
                               note=row.get("note", "")[:255])
    clean(pay)
    pay.save()


def _salary_tax_year(row, options):
    """
    A person's tax year beyond this payroll (O716): the regime chosen, a previous employer's salary and tax, and
    at a mid-year go-live what the old payroll paid and deducted in the year before the books opened, which this
    payroll's first month counts as paid and deducted already.
    """
    from apps.hr.models import Employee
    from apps.hr.salary_tax import EmployeeTaxYear, Regime

    employee = by_code(Employee, row, "employee_number", field_name="employee_number")
    year = date(row, "year_start")
    regime = (row.get("regime") or Regime.NEW).lower()
    if regime not in Regime.values:
        raise RowError("regime", f"is new or old, not {row.get('regime')!r}.")
    once_only(f"{employee.employee_number}'s tax year from {year:%d-%m-%Y}",
              EmployeeTaxYear.objects.filter(employee=employee, year_start=year).order_by("pk"),
              "Change it on the person's tax year (People > Tax years) instead.", column="year_start")
    figures = {}
    for name in ("previous_salary", "previous_tax", "brought_salary", "brought_tax", "deductions"):
        figures[name] = decimal(row, name, places=2) or Decimal("0")
        if figures[name] < 0:
            raise RowError(name, "cannot be below nothing.")
    saved(EmployeeTaxYear(employee=employee, year_start=year, regime=regime, note=row.get("note", "")[:255],
                          **figures), {"year_start": "year_start", "deductions": "deductions", "regime": "regime"})


def _tds_year_to_date(row, options):
    """
    What the old books credited to a vendor under a TDS section earlier in the year the books opened in, and how
    much of it no tax was deducted on (O715): this payroll's first bills count it towards the year's threshold and
    catch its untaxed part up once.
    """
    from apps.accounting.models import TdsSection
    from apps.core.models import Party
    from apps.purchasing.models import TdsYearToDate

    vendor = by_code(Party, row, "vendor", role_assignments__role="vendor")
    section = by_code(TdsSection, row, "section")
    year = date(row, "year_start")
    once_only(f"{vendor.code}'s year under {section.code} from {year:%d-%m-%Y}",
              TdsYearToDate.objects.filter(vendor=vendor, section=section, year_start=year).order_by("pk"),
              "Correct it in the old books' figure and bring the year in again on a copy.", column="year_start")
    credited = decimal(row, "credited", places=2, required_=True)
    untaxed = decimal(row, "untaxed", places=2) or Decimal("0")
    if credited < 0 or untaxed < 0:
        raise RowError("credited" if credited < 0 else "untaxed", "cannot be below nothing.")
    if untaxed > credited:
        raise RowError("untaxed", f"{untaxed} is more than the {credited} credited.")
    if year.month != 4 or year.day != 1:
        raise RowError("year_start", "a financial year starts on 1 April.")
    saved(TdsYearToDate(vendor=vendor, section=section, year_start=year, credited=credited, untaxed=untaxed,
                        note=row.get("note", "")[:255]))


def _price(row, options):
    from apps.core.models import Currency
    from apps.inventory.models import Item
    from apps.sales.models import PriceList, PriceListItem

    code = required(row, "price_list")
    price_list = PriceList.objects.filter(code=code).first()
    if price_list is None:
        price_list = PriceList(code=code, name=row.get("price_list_name") or code,
                               currency=by_code(Currency, row, "currency", required_=False))
        clean(price_list, {"code": "price_list", "name": "price_list_name"})
        price_list.save()
    item = by_code(Item, row, "sku", field_name="sku")
    entry = PriceListItem(price_list=price_list, item=item,
                          unit_price=decimal(row, "unit_price", places=2, required_=True))
    breaks = decimal(row, "min_quantity", places=4)
    if breaks is not None:
        entry.min_quantity = breaks
    if PriceListItem.objects.filter(price_list=price_list, item=item, min_quantity=entry.min_quantity).exists():
        raise RowError("sku", f"{code} already prices {item.sku} from {entry.min_quantity}.")
    clean(entry)
    entry.save()


def _vendor_price(row, options):
    from apps.core.models import Currency, Party
    from apps.inventory.models import Item
    from apps.purchasing.models import VendorPrice

    vendor = by_code(Party, row, "vendor", role_assignments__role="vendor")
    item = by_code(Item, row, "sku", field_name="sku")
    price = VendorPrice(vendor=vendor, item=item, unit_price=decimal(row, "unit_price", places=2, required_=True),
                        currency=by_code(Currency, row, "currency", required_=False) or vendor.default_currency,
                        vendor_item_code=row.get("vendor_item_code", "")[:64],
                        valid_from=date(row, "valid_from", required_=False),
                        valid_to=date(row, "valid_to", required_=False),
                        is_preferred=yes_no(row, "is_preferred", False))
    breaks = decimal(row, "min_quantity", places=4)
    if breaks is not None:
        price.min_quantity = breaks
    lead = whole_number(row, "lead_time_days")
    if lead is not None:
        price.lead_time_days = lead
    # Run twice, the file made a second price for every row: the same vendor, item, currency, break
    # and start, two agreements where there is one (review of O280, item 7).
    once_only(f"{vendor.code}'s price for {item.sku} in {price.currency_id and price.currency.code} from "
              f"{format(price.min_quantity.normalize(), 'f')}" + (f", valid from {price.valid_from}" if price.valid_from else ""),
              VendorPrice.objects.filter(vendor=vendor, item=item, currency=price.currency,
                                         min_quantity=price.min_quantity, valid_from=price.valid_from).order_by("pk"),
              "Change that price on the vendor prices screen instead.", column="sku")
    clean(price)
    price.save()


COLUMNS = {
    # reference is the old order's number; the customer's own PO and the vendor's reference have columns of their
    # own (O713), last, so a file made before them still reads.
    "open_sales_orders": ["customer", "reference", "date", "currency", "payment_terms", "sku", "description",
                          "quantity", "uom", "unit_price", "delivery_date", "warehouse", "taxes", "customer_po",
                          "customer_po_date"],
    "open_purchase_orders": ["vendor", "reference", "date", "currency", "sku", "description", "quantity", "uom",
                             "unit_price", "expected_date", "warehouse", "taxes", "vendor_reference"],
    # An order with goods received and not billed (O696): each line's open quantity (still to come and received
    # unbilled), and what of it was received, on which day, on which receipt, at which rate.
    "open_receipts": ["vendor", "reference", "date", "currency", "sku", "description", "quantity", "uom",
                      "unit_price", "expected_date", "warehouse", "taxes", "received", "received_on", "receipt",
                      "exchange_rate", "vendor_reference"],
    # The last four are what the asset stands on (O703), each blank for its category's.
    "fixed_assets": ["name", "category", "vendor", "acquisition_date", "in_service_date", "cost", "salvage_value",
                     "life_months", "depreciated_to_date", "method", "asset_account", "accumulated_account",
                     "tax_block"],
    "compensation": ["employee_number", "component", "amount", "effective_from", "effective_to", "note"],
    # A person's tax year beyond this payroll (O716): regime, previous employer, the old payroll's year to date.
    "salary_tax_years": ["employee_number", "year_start", "regime", "previous_salary", "previous_tax",
                         "brought_salary", "brought_tax", "deductions", "note"],
    # What the old books credited to each vendor under a TDS section in the year before go-live (O715).
    "tds_year_to_date": ["vendor", "section", "year_start", "credited", "untaxed", "note"],
    "price_lists": ["price_list", "price_list_name", "currency", "sku", "min_quantity", "unit_price"],
    "vendor_prices": ["vendor", "sku", "unit_price", "currency", "min_quantity", "vendor_item_code",
                      "lead_time_days", "valid_from", "valid_to", "is_preferred"],
}

CUTOVER_PER_ROW = {
    **{kind: _spec(kind) for kind in SPEC_MODELS},
    "fixed_assets": _fixed_asset,
    "compensation": _compensation,
    "salary_tax_years": _salary_tax_year,
    "tds_year_to_date": _tds_year_to_date,
    "price_lists": _price,
    "vendor_prices": _vendor_price,
}
CUTOVER_WHOLE_FILE = {
    "open_sales_orders": _open_orders("sales"),
    "open_purchase_orders": _open_orders("purchasing"),
    "open_receipts": _open_orders("purchasing", receiving=True),
}
# The order book is part of the opening position: each asks once_only() (importer.OPENING).
CUTOVER_OPENING = {kind: CUTOVER_WHOLE_FILE[kind] for kind in ("open_sales_orders", "open_purchase_orders",
                                                                 "open_receipts")}
CUTOVER = (*SPEC_MODELS, "open_sales_orders", "open_purchase_orders", "open_receipts", "fixed_assets", "compensation",
           "salary_tax_years", "tds_year_to_date", "price_lists", "vendor_prices")
