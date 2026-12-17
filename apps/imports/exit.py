"""
The way back: the opening position as at a day, written out in the import's own files (importer.COLUMNS,
cutover.COLUMNS), so the old system's import, or this one's, can take it in again.

Everything is read from the ledgers that produced it, as at the close of the day, never from a stored figure:
the trial balance from the journal, what is due on each document by replaying what settled it up to that day
(accounting.restatement.document_open_on), the stock from its movements (CLAUDE.md, "Derived, not stored"), and
the order book from what had shipped or come in by then.

Receivables, payables and stock leave as documents, as they came in: the import refuses their control accounts
in the balances file (importer._opening_balances). Goods received not billed leave with their orders (open_receipts.csv), each line at what is still to come and
what came in unbilled, which the import puts on GRNI. The fixed assets leave as the register (fixed_assets.csv), each
at its cost and what was depreciated through the day, for the same reason: each brings its own cost and
depreciation in. The opening-balance account in the balances file carries what the documents and the register will
credit and debit it with, so it is nothing again once everything is in, as at go-live.

Nothing here writes. `figures()` reads, `write()` puts the rows on disk, `footing()` reads the files back and says
where they disagree with the ledger. The command (export_for_exit) runs the reading in one read-only transaction.
"""

import csv
import io
import os
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from apps.accounting.models import round_money
from apps.core.csvrows import read

from .cutover import COLUMNS as CUTOVER_COLUMNS
from .importer import COLUMNS

# What a party's row leaves out: a person's particulars (PAN, bank), which go back by hand if at all.
PERSONAL = ("pan", "bank_account_name", "bank_name", "bank_account_number", "bank_ifsc")

FILES = {
    "parties": [column for column in COLUMNS["parties"] if column not in PERSONAL],
    "items": COLUMNS["items"],
    "opening_balances": COLUMNS["opening_balances"],
    "open_invoices": COLUMNS["open_invoices"],
    "open_bills": COLUMNS["open_bills"],
    "opening_stock": COLUMNS["opening_stock"],
    "open_sales_orders": CUTOVER_COLUMNS["open_sales_orders"],
    "open_purchase_orders": CUTOVER_COLUMNS["open_purchase_orders"],
    "fixed_assets": CUTOVER_COLUMNS["fixed_assets"],
    "open_receipts": CUTOVER_COLUMNS["open_receipts"],
}

# StockMovement.unit_cost's eight places, which the opening-stock line keeps too (O695): a row's quantity times
# its cost comes back to the paisa it left at while the quantity is below a million of the stocking unit, and
# footing() says so where it does not.
EXACT = Decimal("0.00000001")


class ExitRefused(Exception):
    """The export cannot be made as asked; the message says why, in words."""


def text(value):
    """A cell: exact decimals without an exponent, ISO days, yes/no, codes."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Decimal):
        return format(value.normalize() + 0, "f")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def money(value):
    return format(round_money(Decimal(value)) + 0, "f")


@dataclass
class Export:
    as_of: object
    opening_account: object
    rows: dict = field(default_factory=lambda: {kind: [] for kind in FILES})
    ledger: dict = field(default_factory=dict)  # account code -> balance (debit positive) as at the day
    documented: dict = field(default_factory=dict)  # account code -> what brings it in instead of a balance
    receivable: Decimal = Decimal("0")  # the receivable control accounts' balance in the ledger
    payable: Decimal = Decimal("0")  # the payable control accounts' (a credit: negative)
    stock_ledger: Decimal = Decimal("0")  # the stock ledger's value, item by warehouse, each to the paisa
    inventory: Decimal = Decimal("0")  # the inventory accounts' balance in the ledger
    grni: Decimal = Decimal("0")  # the GRNI account's (a credit: negative)
    registered: dict = field(default_factory=dict)  # account code -> the register that brings it in (fixed assets)
    taken_otherwise: dict = field(default_factory=dict)  # account code -> what this system's import asks instead
    unplaced: list = field(default_factory=list)  # stock the files cannot carry, in words


# -- reading ---------------------------------------------------------------


def figures(as_of, opening_account):
    """Every file's rows and the ledger's own figures, as at the close of `as_of`. Reads only."""
    export = Export(as_of=as_of, opening_account=opening_account)
    _balances(export)
    names = {"parties": set(), "items": set()}
    _documents(export, "receivable", names)
    _documents(export, "payable", names)
    _stock(export, names)
    _orders(export, "sales", names)
    _orders(export, "purchasing", names)
    _fixed_assets(export, names)
    _opening_balances(export)
    _parties(export, names["parties"])
    _items(export, names["items"])
    return export


def _balances(export):
    from apps.accounting.balances import side
    from apps.accounting.reports import trial_balance
    from apps.assets.models import AssetCategory
    from apps.core.models import Company
    from apps.inventory.reports import reconcile_to_ledger

    export.ledger = {row["account"].code: row["balance"]
                     for row in trial_balance(as_of=export.as_of)["rows"] if row["balance"]}
    for name in ("receivable", "payable"):
        for account in side(name).control_accounts():
            export.documented[account.code] = f"open_{'invoices' if name == 'receivable' else 'bills'}.csv"
            setattr(export, name, getattr(export, name) + export.ledger.get(account.code, Decimal("0")))
    stock = reconcile_to_ledger(as_of=export.as_of)
    for row in stock["rows"]:
        export.documented[row["account"].code] = "opening_stock.csv"
        export.inventory += export.ledger.get(row["account"].code, Decimal("0"))
    company = Company.get()
    if company.default_inventory_account_id and company.default_inventory_account.code not in export.documented:
        export.documented[company.default_inventory_account.code] = "opening_stock.csv"
        export.inventory += export.ledger.get(company.default_inventory_account.code, Decimal("0"))
    # The accounts the register stands on, which the balances file refuses (importer._opening_balances): each
    # category's, and each asset's own as it went into service (O696).
    from apps.assets.models import FixedAsset

    for pair in (*AssetCategory.objects.values_list("asset_account__code", "accumulated_account__code"),
                 *FixedAsset.objects.values_list("asset_account__code", "accumulated_account__code")):
        for code in pair:
            if code:
                export.registered[code] = "fixed_assets.csv"
    # Goods received not billed come in as the receipts that put them there (open_receipts.csv, O696).
    if company.grni_account_id:
        export.documented[company.grni_account.code] = "open_receipts.csv"
        export.grni = export.ledger.get(company.grni_account.code, Decimal("0"))


def filed_as(document):
    """
    The number a document is known by outside: its own, or for one brought in as the opening position (an open
    invoice or bill, an opening receipt) the old system's, kept as its reference. Written back as its number, an
    old invoice left under a number the old system never issued (O712).
    """
    if document.is_opening_balance and document.reference:
        return document.reference
    return document.number or document.reference


def _documents(export, name, names):
    """Each invoice (or bill) with anything due at the close of the day, at what was due, as it was booked."""
    from apps.accounting.balances import side
    from apps.accounting.restatement import document_open_on

    which = side(name)
    accounts = list(which.control_accounts())
    documents = (which.model.objects
                 .filter(posted=True, **{f"{which.date_field}__lte": export.as_of,
                                         f"{which.notes_field}__isnull": True,
                                         f"{which.control_field}__in": accounts})
                 .select_related(which.party_field, "currency", "payment_terms")
                 .order_by(which.date_field, "number", "pk"))
    kind = "open_invoices" if name == "receivable" else "open_bills"
    for document in documents:
        due = document_open_on(document, export.as_of, document.settled_otherwise_on())
        if due <= 0:
            continue
        party = getattr(document, which.party_field)
        names["parties"].add(party.pk)
        export.rows[kind].append({
            which.party_field: party.code,
            # The number it was filed under, which a note raised on it later names (docs/IMPORT.md): an opening
            # balance's is the old system's, kept as its reference, as the GST return reports it (O712).
            "reference": filed_as(document),
            "date": getattr(document, which.date_field),
            "amount": round_money(due),
            "payment_terms": document.payment_terms.code if document.payment_terms_id else "",
            "currency": document.currency.code if document.currency_id else "",
            # The rate it posted at, kept on it (mistake 4): the import refuses a row its day's rate disagrees with.
            "exchange_rate": document.exchange_rate or Decimal("1"),
        })


def _stock(export, names):
    """
    What was on each shelf at the close of the day: the quantity by item, warehouse, bin and lot from the
    movements, each counted on the day its entry is dated as the value's are (booked_on, O700), and the value
    by item and warehouse from the replay (the grain the cost is kept at), shared over its bins and lots by
    quantity, total first, divide last (accounting.balances.spread).
    """
    from django.db.models import Sum

    from apps.accounting.balances import spread
    from apps.inventory.costing import preloaded
    from apps.inventory.models import Item, StockMovement, Warehouse

    held = (StockMovement.objects.filter(booked_on__lte=export.as_of, item__track_inventory=True)
            .values("item", "warehouse", "bin", "lot").annotate(quantity=Sum("quantity")))
    places = defaultdict(list)
    for row in held:
        places[(row["item"], row["warehouse"])].append(row)
    for row in (StockMovement.objects.filter(booked_on__lte=export.as_of, item__track_inventory=True)
                .values("item", "warehouse").distinct()):
        places.setdefault((row["item"], row["warehouse"]), [])
    items = Item.objects.in_bulk({item for item, _ in places})
    shelves = Warehouse.objects.in_bulk({warehouse for _, warehouse in places})
    from apps.inventory.bins import StorageBin
    from apps.inventory.tracking import Lot

    bins = StorageBin.objects.in_bulk({row["bin"] for rows in places.values() for row in rows if row["bin"]})
    lots = Lot.objects.in_bulk({row["lot"] for rows in places.values() for row in rows if row["lot"]})
    with preloaded(list(items.values()), list(shelves.values()), export.as_of):
        for (item_id, warehouse_id), rows in sorted(
                places.items(), key=lambda pair: (items[pair[0][0]].sku, shelves[pair[0][1]].code)):
            item, shelf = items[item_id], shelves[warehouse_id]
            quantity, value = item.valuation_at(shelf, as_of=export.as_of)
            worth = round_money(value)
            export.stock_ledger += worth
            on_hand = sorted((row for row in rows if row["quantity"]),
                             key=lambda row: (bins[row["bin"]].code if row["bin"] else "",
                                              lots[row["lot"]].code if row["lot"] else ""))
            if any(row["quantity"] < 0 for row in on_hand):
                export.unplaced.append(f"{item.sku} in {shelf.code} stands below nothing in a bin or lot: "
                                       "count it and adjust before going back.")
                continue
            if not on_hand:
                if worth:
                    export.unplaced.append(f"{item.sku} in {shelf.code} holds {worth} with nothing on the shelf: "
                                           "the files carry quantities, so that value goes back in none.")
                continue
            names["items"].add(item_id)
            for row, share in zip(on_hand, spread(worth, [row["quantity"] for row in on_hand])):
                lot = lots[row["lot"]] if row["lot"] else None
                export.rows["opening_stock"].append({
                    "sku": item.sku, "warehouse": shelf.code, "quantity": row["quantity"],
                    "unit_cost": (share / row["quantity"]).quantize(EXACT),
                    "lot": lot.code if lot else "", "bin": bins[row["bin"]].code if row["bin"] else "",
                    "expires_on": lot.expires_on if lot else None,
                    "manufactured_on": lot.manufactured_on if lot else None,
                    "_value": share,
                })


def _orders(export, side, names):
    """
    Each confirmed order's lines with something still to ship (or to come in) at the close of the day. A purchase
    order with goods on it received and not billed by then leaves whole in open_receipts.csv instead (O696): each
    line at what is still to come and what came in unbilled, with how much of it that is, the day it last came in,
    on which receipt and at which rate, so the import puts it on GRNI for the bills to clear.
    """
    from apps.core.models import to_date
    from apps.purchasing.models import net_unit_price

    if side == "sales":
        from apps.sales.models import SalesOrder as Order

        who, when, moved, done, kind = "customer", "delivery_date", "delivery_lines", "delivery", "open_sales_orders"
        moved_field, day_field = "quantity_shipped", "delivery_date"
    else:
        from apps.purchasing.models import PurchaseOrder as Order

        who, when, moved, done, kind = ("vendor", "expected_date", "receipt_lines", "receipt",
                                        "open_purchase_orders")
        moved_field, day_field = "quantity_received", "receipt_date"
    orders = (Order.objects.filter(status="confirmed", order_date__lte=export.as_of)
              .select_related(who, "currency").order_by("order_date", "number", "pk"))
    for order in orders:
        rows = []
        for line in order.lines.filter(item__isnull=False).select_related("item", "uom", "warehouse").order_by("pk"):
            closed = line.closed_short_at is not None and to_date(line.closed_short_at) <= export.as_of
            by_then = getattr(line, moved).filter(**{f"{done}__posted": True,
                                                    f"{done}__{day_field}__lte": export.as_of})
            out = sum((row[moved_field] for row in by_then.filter(**{f"{done}__reverses__isnull": True})
                       .values(moved_field)), Decimal("0"))
            back = sum((row[moved_field] for row in by_then.filter(**{f"{done}__reverses__isnull": False})
                        .values(moved_field)), Decimal("0"))
            gone = out - back
            least = line.least_accepted() if side == "sales" else line.quantity
            still = Decimal("0") if closed or gone >= least else max(line.quantity - gone, Decimal("0"))
            unbilled, last = (Decimal("0"), None) if side == "sales" else _received_unbilled(line, gone, export.as_of)
            if still <= 0 and unbilled <= 0:
                continue
            party = getattr(order, who)
            names["parties"].add(party.pk)
            names["items"].add(line.item_id)
            taxes = [tax.code for tax in line.taxes.all().order_by("code")]
            # Under the old system's number where it came in with one at go-live (O713), as filed_as() does for an
            # invoice; the customer's PO or the vendor's reference in its own column, not in place of the number.
            row = {
                who: party.code, "reference": order.old_number or order.number, "date": order.order_date,
                "currency": order.currency.code if order.currency_id else "",
                "sku": line.item.sku, "description": line.description, "quantity": still + unbilled,
                "uom": (line.uom or line.item.uom).code, "unit_price": net_unit_price(line),
                when: getattr(line, when), "warehouse": line.warehouse.code if line.warehouse_id else "",
                "taxes": ";".join(taxes) or "none",
            }
            if side == "sales":
                row.update({"payment_terms": order.payment_terms.code if order.payment_terms_id else "",
                            "customer_po": order.reference, "customer_po_date": order.customer_po_date})
            else:
                row["vendor_reference"] = order.reference
            if unbilled > 0:
                row.update({"received": unbilled, "received_on": last.receipt.receipt_date,
                            "receipt": filed_as(last.receipt), "exchange_rate": last.receipt.exchange_rate or Decimal("1"),
                            "warehouse": last.warehouse.code})
            rows.append(row)
        export.rows["open_receipts" if any(row.get("received") for row in rows) else kind].extend(rows)


def _received_unbilled(line, received, as_of):
    """(quantity, the last receipt line) of an order line received by the day and not billed by it, net of notes."""
    billed = Decimal("0")
    for bill_line in line.bill_lines.filter(bill__posted=True, bill__bill_date__lte=as_of).select_related("bill"):
        billed += -bill_line.quantity if bill_line.bill.debits_id else bill_line.quantity
    unbilled = received - billed
    if unbilled <= 0:
        return Decimal("0"), None
    last = (line.receipt_lines.filter(receipt__posted=True, receipt__reverses__isnull=True,
                                      receipt__receipt_date__lte=as_of)
            .select_related("receipt", "warehouse").order_by("-receipt__receipt_date", "-pk").first())
    return unbilled, last


def _fixed_assets(export, names):
    """
    Each asset on the register at the close of the day, in the fixed_assets kind's own columns: in service by then
    and not disposed of by then, at its cost and what was depreciated through the day (its charges with a month end
    on or before it, and what an old system took before this one), which the import puts on its accounts and
    carries on from (O696).
    """
    from django.db.models import Q

    from apps.assets.models import AssetStatus, FixedAsset

    assets = (FixedAsset.objects.filter(in_service_date__lte=export.as_of)
              .exclude(status__in=(AssetStatus.DRAFT, AssetStatus.CANCELLED))
              .filter(Q(disposed_on__isnull=True) | Q(disposed_on__gt=export.as_of))
              .select_related("category", "vendor", "asset_account", "accumulated_account", "tax_block")
              .order_by("category__code", "name", "pk"))
    seen = set()
    for asset in assets:
        if (asset.category_id, asset.name) in seen:
            # The import takes one asset of a name in a category (cutover._fixed_asset): the second is refused.
            export.unplaced.append(f"{asset.category.code} holds two assets named {asset.name!r}: the import brings "
                                   "in one of a name; rename one and export again.")
        seen.add((asset.category_id, asset.name))
        if asset.status == AssetStatus.IN_SERVICE and asset.periods_due(export.as_of):
            # Brought back, its depreciation is the old system's to the day: a month not charged would never be.
            export.unplaced.append(f"{asset} has depreciation not charged for months to the day "
                                   f"({', '.join(f'{day:%b %Y}' for day in asset.periods_due(export.as_of))}): run "
                                   "depreciation through the day, and export again.")
        if asset.vendor_id:
            names["parties"].add(asset.vendor_id)
        export.rows["fixed_assets"].append({
            "name": asset.name, "category": asset.category.code, "vendor": asset.vendor.code if asset.vendor_id else "",
            "acquisition_date": asset.acquisition_date, "in_service_date": asset.in_service_date, "cost": asset.cost,
            "salvage_value": asset.salvage_value, "life_months": asset.life_months,
            "depreciated_to_date": asset.accumulated(as_of=export.as_of),
            # What it stands on, as it kept them from the day it went into service, never its category's as the
            # category stands now (O703): moved since, the category would bring it back on its new method and
            # accounts. In service by the day, it holds all but a block its category never had.
            "method": asset.method, "asset_account": asset.asset_account.code,
            "accumulated_account": asset.accumulated_account.code,
            "tax_block": asset.tax_block.code if asset.tax_block_id else "",
        })
    for asset in (FixedAsset.objects.filter(status=AssetStatus.DRAFT, capitalisation_entry__isnull=False,
                                            capitalisation_entry__date__lte=export.as_of)
                  .order_by("pk")):
        export.unplaced.append(f"{asset} is on the books at its cost and not yet in service, which fixed_assets.csv "
                               "cannot say: put it into service, or take its capitalisation back, and export again.")


def _opening_balances(export):
    """
    Every account's balance but those brought in as documents, and the opening-balance account carrying
    what those documents will put on it, so the file balances and that account is nothing again once all
    is in: open invoices credit it with what is owed, open bills debit it, opening stock credits it.
    """
    from apps.accounting.models import Account

    names = dict(Account.objects.filter(code__in=export.ledger).values_list("code", "name"))
    elsewhere = {*export.documented, *export.registered}
    documented = sum((export.ledger.get(code, Decimal("0")) for code in elsewhere), Decimal("0"))
    rows = dict(export.ledger)
    for code in elsewhere:
        rows.pop(code, None)
    opening = export.opening_account.code
    rows[opening] = rows.get(opening, Decimal("0")) + documented
    for code in sorted(rows):
        balance = rows[code]
        if not balance:
            continue
        export.rows["opening_balances"].append({
            "account": code, "debit": balance if balance > 0 else None, "credit": -balance if balance < 0 else None,
            "description": ("Opening balances, with what the open documents, the stock and the register put on it"
                            if code == opening else names.get(code, "")),
        })


def _parties(export, named):
    from apps.core.models import AddressType, Party, PartyRole

    parties = (Party.objects.filter(pk__in=named) | Party.objects.filter(is_active=True)).distinct()
    for party in parties.select_related("default_currency", "payment_terms").order_by("code"):
        roles = sorted(set(party.role_assignments.exclude(role=PartyRole.EMPLOYEE).values_list("role", flat=True)))
        if not roles:
            continue  # an employee alone: people are not in this export
        tax = getattr(party, "tax_profile", None)
        customer = getattr(party, "customer_profile", None)
        address = (party.addresses.filter(address_type=AddressType.BILLING, is_active=True)
                   .select_related("country").order_by("pk").first())
        export.rows["parties"].append({
            "code": party.code, "name": party.name, "roles": ";".join(roles), "legal_name": party.legal_name,
            "email": party.email, "phone": party.phone,
            "currency": party.default_currency.code if party.default_currency_id else "",
            "payment_terms": party.payment_terms.code if party.payment_terms_id else "",
            "gstin": tax.gstin if tax else "", "gst_state": tax.gst_state if tax else "",
            "gst_registration": tax.gst_registration if tax else "",
            "credit_limit": customer.credit_limit if customer and PartyRole.CUSTOMER in roles else None,
            "address_line1": address.line1 if address else "", "address_line2": address.line2 if address else "",
            "city": address.city if address else "", "state": address.state if address else "",
            "postal_code": address.postal_code if address else "",
            "country": address.country.code if address and address.country_id else "",
            "tds_section": tax.tds_section.code if tax and tax.tds_section_id else "",
            "msme_category": tax.msme_category if tax else "", "udyam_number": tax.udyam_number if tax else "",
        })


def _items(export, named):
    from apps.inventory.models import Item

    items = (Item.objects.filter(pk__in=named) | Item.objects.filter(is_active=True)).distinct()
    for item in items.select_related("uom").order_by("sku"):
        export.rows["items"].append({
            "sku": item.sku, "name": item.name, "uom": item.uom.code if item.uom_id else "",
            "item_type": item.item_type, "hsn_code": item.hsn_code, "track_inventory": item.track_inventory,
            "costing_method": item.costing_method, "tracking": item.tracking, "sale_price": item.sale_price,
            "standard_cost": item.standard_cost, "stock_class": item.stock_class,
            "sales_taxes": ";".join(item.sales_taxes.order_by("code").values_list("code", flat=True)),
            "purchase_taxes": ";".join(item.purchase_taxes.order_by("code").values_list("code", flat=True)),
        })


# -- writing and reading back -----------------------------------------------


def write(export, directory):
    """Each file in its kind's columns, in order. Returns the paths written."""
    written = []
    for kind, columns in FILES.items():
        path = os.path.join(directory, f"{kind}.csv")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            out = csv.writer(handle)
            out.writerow(columns)
            for row in export.rows[kind]:
                out.writerow([money(row[column]) if column in ("debit", "credit", "amount") and row.get(column)
                              is not None else text(row.get(column)) for column in columns])
        written.append(path)
    return written


def _rows_of(directory, kind):
    with open(os.path.join(directory, f"{kind}.csv"), encoding="utf-8") as handle:
        return read(handle.read())


def footing(export, directory):
    """
    What the files say, worked out from the files themselves as the import would post them, beside what the
    ledger says: [(what, from the ledger, from the files)], and the differences, in words.
    """
    files = {}
    for kind in ("open_invoices", "open_bills"):
        # The import posts one line of the amount at the rate: the base it puts on the control account.
        files[kind] = sum((round_money(Decimal(row["amount"]) * Decimal(row.get("exchange_rate") or "1"))
                           for row in _rows_of(directory, kind)), Decimal("0"))
    # The import posts each line at its quantity times its cost, to the paisa (StockAdjustmentLine).
    stock_rows = _rows_of(directory, "opening_stock")
    files["opening_stock"] = sum((round_money(Decimal(row["quantity"]) * Decimal(row["unit_cost"]))
                                  for row in stock_rows), Decimal("0"))
    # Each received line at its price and rate, to the paisa, as the opening receipt books it (_post_opening).
    files["open_receipts"] = sum((round_money(Decimal(row["received"]) * (
        Decimal(row["unit_price"]) * Decimal(row.get("exchange_rate") or "1")).quantize(Decimal("0.000001")))
        for row in _rows_of(directory, "open_receipts") if row.get("received")), Decimal("0"))
    # The register: each asset's cost on its asset account, what was depreciated on its accumulated account, as
    # the fixed_assets import posts them (FixedAsset._bring_in_as_an_opening_balance): the row's own, its category's
    # where the cell is blank (cutover._stands_on, O703).
    from apps.assets.models import AssetCategory

    categories = AssetCategory.objects.select_related("asset_account", "accumulated_account").in_bulk(field_name="code")
    register = defaultdict(Decimal)
    for row in _rows_of(directory, "fixed_assets"):
        category = categories[row["category"]]
        register[row.get("asset_account") or category.asset_account.code] += Decimal(row["cost"])
        register[row.get("accumulated_account") or category.accumulated_account.code] -= Decimal(
            row["depreciated_to_date"] or "0")
    balances = {}
    for row in _rows_of(directory, "opening_balances"):
        balances[row["account"]] = (balances.get(row["account"], Decimal("0")) + Decimal(row["debit"] or "0")
                                    - Decimal(row["credit"] or "0"))
    # The trial balance the files make once all is in: the balances, the documents on their control accounts,
    # and the opening-balance account less what the documents and the stock put on it.
    opening = export.opening_account.code
    made = dict(balances)
    made[opening] = made.get(opening, Decimal("0")) - files["open_invoices"] + files["open_bills"] - files[
        "opening_stock"] - sum(register.values(), Decimal("0")) + files["open_receipts"]
    for code, amount in register.items():
        made[code] = made.get(code, Decimal("0")) + amount
    from_files = {
        "debit": sum((value for value in made.values() if value > 0), Decimal("0"))
        + files["open_invoices"] + files["opening_stock"],
        "credit": sum((-value for value in made.values() if value < 0), Decimal("0")) + files["open_bills"]
        + files["open_receipts"],
    }
    kept = {code: value for code, value in export.ledger.items() if code not in export.documented}
    lines = [
        ("Trial balance, debits", sum((v for v in export.ledger.values() if v > 0), Decimal("0")),
         from_files["debit"]),
        ("Trial balance, credits", sum((-v for v in export.ledger.values() if v < 0), Decimal("0")),
         from_files["credit"]),
        ("Receivables due", export.receivable, files["open_invoices"]),
        ("Payables due", -export.payable, files["open_bills"]),
        ("Stock value (stock ledger)", export.stock_ledger, files["opening_stock"]),
        ("Stock value (inventory accounts)", export.inventory, files["opening_stock"]),
        ("Goods received not billed", -export.grni, files["open_receipts"]),
        ("Fixed assets, cost less depreciation", sum((export.ledger.get(code, Decimal("0"))
                                                      for code in export.registered), Decimal("0")),
         sum(register.values(), Decimal("0"))),
    ]
    problems = []
    for what, ledger, made_up in lines:
        if ledger != made_up:
            problems.append(f"{what}: the ledger holds {money(ledger)} as at {export.as_of:%d-%m-%Y}, the files "
                            f"come to {money(made_up)}, {money(made_up - ledger)} apart.")
    for code in sorted(set(kept) | set(made)):
        if code == opening:
            continue
        if kept.get(code, Decimal("0")) != made.get(code, Decimal("0")):
            problems.append(f"Account {code}: the ledger holds {money(kept.get(code, 0))}, opening_balances.csv "
                            f"{money(made.get(code, 0))}.")
    if made.get(opening, Decimal("0")) != export.ledger.get(opening, Decimal("0")):
        problems.append(f"The opening-balance account {opening} would hold {money(made.get(opening, 0))} once all is "
                        f"in, where the ledger holds {money(export.ledger.get(opening, 0))}.")
    if export.receivable != files["open_invoices"]:
        problems.append("What the receivable holds beside the open invoices is money on account or a credit note "
                        "not yet set against an invoice, which no file carries: apply it or refund it, and export "
                        "again.")
    if -export.payable != files["open_bills"]:
        problems.append("What the payable holds beside the open bills is money paid ahead or a debit note not yet "
                        "set against a bill, which no file carries: apply it, and export again.")
    if -export.grni != files["open_receipts"]:
        problems.append("What GRNI holds beside the goods received and not billed is goods billed ahead of their "
                        "receipt, or received at another price or rate than the order's on one line, which no file "
                        "carries: receive them, or bill them, and export again.")
    if export.stock_ledger != export.inventory:
        problems.append("The shelf and the inventory accounts disagree as at the day: a stock document dated on or "
                        "before it and posted after it moved the books on its date and the shelf when it posted "
                        "(Stores, Stock reconciliation, as at the day, names the account). Export as at a day after "
                        "it posted, or once the two agree.")
    problems.extend(export.unplaced)
    return lines, problems


def totals(export, lines, problems, directory):
    """totals.txt: each figure from the ledger and from the files, and what a reader going back must know."""
    out = io.StringIO()
    out.write(f"Exit export as at the close of {export.as_of:%d-%m-%Y}\n")
    out.write(f"Opening-balance account: {export.opening_account.code} {export.opening_account.name}\n\n")
    width = max(len(what) for what, _, _ in lines)
    out.write(f"{'':{width}}  {'ledger':>18}  {'files':>18}\n")
    for what, ledger, made_up in lines:
        out.write(f"{what:{width}}  {money(ledger):>18}  {money(made_up):>18}\n")
    out.write("\n")
    for kind in FILES:
        out.write(f"{kind}.csv: {len(export.rows[kind])} rows\n")
    out.write("\nBrought in as documents, not as balances: " + ", ".join(
        f"{code} ({what})" for code, what in sorted(export.documented.items())) + ".\n")
    if export.registered:
        out.write("Brought in as the fixed-asset register, not as balances: " + ", ".join(
            f"{code} ({what})" for code, what in sorted(export.registered.items())) + ".\n")
    taken = [code for code in sorted(export.taken_otherwise) if export.ledger.get(code)]
    if taken:
        out.write("In opening_balances.csv for the old system, and refused as a balance by this system's import: "
                  + ", ".join(f"{code} ({export.taken_otherwise[code]})" for code in taken) + ".\n")
    out.write("\n" + ("The files foot to the ledger.\n" if not problems else
                      "THE FILES DO NOT FOOT TO THE LEDGER:\n" + "".join(f"- {line}\n" for line in problems)))
    with open(os.path.join(directory, "totals.txt"), "w", encoding="utf-8") as handle:
        handle.write(out.getvalue())
    return out.getvalue()
