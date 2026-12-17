"""
Bringing the old system's records in, from CSV files, once, at go-live.

In the order they depend on each other: parties, items, then the
opening position (stock on hand, invoices still owed, bills still owing,
and every other balance on the trial balance) here, and in cutover.py
what the plant makes, the order book, the asset register, pay and
prices. docs/IMPORT.md gives each file's columns.

Every row is built through the models, so it meets the rules a record
typed in would: a GSTIN is checked, a unit of measure must exist, an
opening invoice posts its journal entry. A file goes in whole or not at
all. Nothing is kept unless every row is clean and the run is told to
commit; a dry run (the default) reports every problem by row and column
and leaves the database as it found it.

The opening position is brought in as documents, not as bare balances,
so it ages, settles and reconciles like anything else: an open invoice
is an invoice against the opening-balance account, stock is a posted
adjustment. Receivables, payables and stock may therefore not appear in
the balances file; their control accounts are refused there.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .base import (  # noqa: F401
    Report, by_code, clean, date, decimal, once_only, rated_on, read, required, saved, stamped_by, yes_no,
)
from .base import RowError, taxes_named
from .cutover import CUTOVER, CUTOVER_OPENING, CUTOVER_PER_ROW, CUTOVER_WHOLE_FILE, cutover_columns

KINDS = ("accounts", "parties", "employees", "customer_reps", "items", "opening_stock", "open_invoices",
         "open_bills", "opening_balances", "shipment_history", *CUTOVER)


# What an employees file may carry of a person's pay details (hr.pay_details.EmployeePayDetails), each column
# named as its field.
PAY_DETAILS = ("account_holder", "account_number", "ifsc", "pan", "date_of_birth", "scheduled_employment",
               "wage_zone", "skill")

# Each kind's columns, in the order a template gives them; docs/IMPORT.md
# says which are required and what each takes. The cutover kinds' are
# read off their models (cutover.py).
COLUMNS = {
    "accounts": ["code", "name", "account_type", "parent", "currency", "holds_money"],
    "parties": ["code", "name", "roles", "legal_name", "email", "phone", "currency", "payment_terms",
                "gstin", "gst_state", "gst_registration", "credit_limit", "address_line1",
                "address_line2", "city", "state", "postal_code", "country",
                "pan", "tds_section", "msme_category", "udyam_number",
                "bank_account_name", "bank_name", "bank_account_number", "bank_ifsc"],
    "employees": ["employee_number", "name", "party_code", "hire_date", "department", "manager",
                  "job_title", "email", "username", "sales_rep", "uan", "esi_number", "work_state", "gender",
                  *PAY_DETAILS],
    "customer_reps": ["customer", "rep"],
    "items": ["sku", "name", "uom", "item_type", "hsn_code", "track_inventory", "costing_method",
              "tracking", "sale_price", "standard_cost", "stock_class", "sales_taxes", "purchase_taxes"],
    "opening_stock": ["sku", "warehouse", "quantity", "unit_cost", "lot", "bin", "expires_on", "manufactured_on"],
    "open_invoices": ["customer", "reference", "date", "amount", "payment_terms", "currency", "exchange_rate"],
    "open_bills": ["vendor", "reference", "date", "amount", "payment_terms", "currency", "exchange_rate"],
    "opening_balances": ["account", "debit", "credit", "description"],
    "shipment_history": ["sku", "warehouse", "month", "quantity", "note"],
}

# What a kind needs beside its file: the go-live date, the opening-balance
# account, the opening-stock reason, a memo; the screen asks for these and
# the command has a flag for each.
NEEDS = {
    "opening_stock": ("date", "reason", "memo"),
    "opening_balances": ("date", "memo"),
    "open_invoices": ("against",),
    "open_bills": ("against",),
    "fixed_assets": ("date",),
}


def columns_of(kind):
    return COLUMNS.get(kind) or cutover_columns(kind)


def template(kind):
    """The header row of a blank file of `kind`."""
    return ",".join(columns_of(kind)) + "\n"


# -- the kinds -----------------------------------------------------------


def _party(row, options):
    from apps.accounting.models import PartyTaxProfile
    from apps.accounting.tds import TdsSection
    from apps.core.models import (
        Address,
        AddressType,
        Country,
        Currency,
        Party,
        PartyBankAccount,
        PartyRole,
        PartyRoleAssignment,
        PaymentTerms,
    )
    from apps.sales.models import CustomerProfile

    code = required(row, "code")
    if Party.objects.filter(code=code).exists():
        raise RowError("code", f"{code!r} already exists.")
    roles = [role.strip().lower() for role in required(row, "roles").replace(",", ";").split(";") if role.strip()]
    allowed = {PartyRole.CUSTOMER, PartyRole.VENDOR, PartyRole.EMPLOYEE, PartyRole.OTHER}
    for role in roles:
        if role not in allowed:
            raise RowError("roles", f"{role!r} is not one of {', '.join(sorted(allowed))}.")
    party = Party(
        code=code, name=required(row, "name"), legal_name=row.get("legal_name", ""),
        email=row.get("email", ""), phone=row.get("phone", ""),
        default_currency=by_code(Currency, row, "currency", required_=False),
        payment_terms=by_code(PaymentTerms, row, "payment_terms", required_=False),
    )
    clean(party)
    party.save()
    for role in roles:
        PartyRoleAssignment.objects.create(party=party, role=role)
    # What is deducted from a vendor's bills and when they are paid by (the review panel's procurement seat): typed
    # in by hand for hundreds of vendors, it is where wrong TDS rates and section 43B(h) disallowances come from.
    section = by_code(TdsSection, row, "tds_section", required_=False)
    if section is not None and PartyRole.VENDOR not in roles:
        raise RowError("tds_section", "is what is deducted from a vendor's bills; this party is not one.")
    taxed = ("gstin", "gst_state", "gst_registration", "pan", "tds_section", "msme_category", "udyam_number")
    if any(row.get(column) for column in taxed):
        profile = PartyTaxProfile(
            party=party, gstin=row.get("gstin", "").upper(), gst_state=row.get("gst_state", ""),
            gst_registration=row.get("gst_registration", "").lower(), pan=row.get("pan", "").upper(),
            tds_section=section, msme_category=row.get("msme_category", "").lower(),
            udyam_number=row.get("udyam_number", ""),
        )
        # Its own checks are of the GSTIN and the state it names; the rest name their field, the column's name.
        clean(profile, {"__all__": "gstin"})
        saved(profile, {"__all__": "gstin"})
    limit = decimal(row, "credit_limit", places=2)
    if limit is not None:
        if PartyRole.CUSTOMER not in roles:
            raise RowError("credit_limit", "is a customer's; this party is not one.")
        profile = CustomerProfile(party=party, credit_limit=limit)
        clean(profile)
        profile.save()
    if row.get("address_line1"):
        address = Address(
            party=party, address_type=AddressType.BILLING, line1=row["address_line1"],
            line2=row.get("address_line2", ""), city=required(row, "city"),
            state=row.get("state", ""), postal_code=row.get("postal_code", ""),
            country=by_code(Country, row, "country", required_=False),
        )
        clean(address, {"line1": "address_line1", "line2": "address_line2"})
        address.save()
    # Where its money goes. It comes in unconfirmed, as one typed in does (g98): nothing is paid to it until someone
    # other than whoever brought it in has checked it against the party's own cancelled cheque or letter.
    banked = ("bank_account_name", "bank_name", "bank_account_number", "bank_ifsc")
    if any(row.get(column) for column in banked):
        account = PartyBankAccount(
            party=party, account_name=row.get("bank_account_name", ""), bank_name=row.get("bank_name", ""),
            account_number=row.get("bank_account_number", ""), ifsc=row.get("bank_ifsc", "").upper(),
            is_primary=True,
        )
        clean(account, {"account_name": "bank_account_name", "account_number": "bank_account_number",
                        "ifsc": "bank_ifsc", "__all__": "bank_account_number"})
        saved(account, {"account_name": "bank_account_name", "account_number": "bank_account_number",
                        "ifsc": "bank_ifsc", "__all__": "bank_account_number"})


def _pay_details(employee, row):
    """
    Where a new employee's pay goes and what the statutory forms read of them, on the row that brings them in. Only a
    person this file makes: an existing employee's bank account is changed on their page, never by a file.
    """
    from apps.hr.pay_details import EmployeePayDetails

    if not any(row.get(column) for column in PAY_DETAILS):
        return
    details = EmployeePayDetails(
        employee=employee, account_holder=row.get("account_holder", ""), account_number=row.get("account_number", ""),
        ifsc=row.get("ifsc", ""), pan=row.get("pan", ""), date_of_birth=date(row, "date_of_birth", required_=False),
        scheduled_employment=row.get("scheduled_employment", ""), wage_zone=row.get("wage_zone", ""),
        skill=row.get("skill", "").lower(),
    )
    clean(details)
    saved(details)


def _account(row, options):
    """
    The plant's own chart beside what setup_indian_books seeded: each bank, loan, asset class and expense
    head of the old trial balance, so opening_balances has an account to name for every line of it. Without
    this the Controller typed every ledger in by hand first (the go-live loading run, 6 November 2026).
    A parent is named by its code, above it in the file or already in.
    """
    from apps.accounting.models import Account, AccountType
    from apps.core.models import Currency

    code = required(row, "code")
    if Account.objects.filter(code=code).exists():
        raise RowError("code", f"{code!r} already exists.")
    kind = required(row, "account_type").strip().lower()
    if kind not in AccountType.values:
        raise RowError("account_type", f"{kind!r} is not one of {', '.join(AccountType.values)}.")
    account = Account(
        code=code, name=required(row, "name"), account_type=kind,
        parent=by_code(Account, row, "parent", required_=False),
        currency=by_code(Currency, row, "currency", required_=False),
        holds_money=yes_no(row, "holds_money", False),
    )
    clean(account)
    account.save()


def _item(row, options):
    from apps.core.models import UnitOfMeasure
    from apps.inventory.models import Item

    sku = required(row, "sku")
    if Item.objects.filter(sku=sku).exists():
        raise RowError("sku", f"{sku!r} already exists.")
    item = Item(
        sku=sku, name=required(row, "name"),
        uom=by_code(UnitOfMeasure, row, "uom"),
        hsn_code=row.get("hsn_code", ""),
        track_inventory=yes_no(row, "track_inventory", True),
        sale_price=decimal(row, "sale_price", places=4),
        standard_cost=decimal(row, "standard_cost", places=4),
    )
    for column in ("item_type", "costing_method", "tracking", "stock_class"):
        if row.get(column):
            setattr(item, column, row[column].lower())
    # What a line of it takes when it names none (O467): an item that declares none is read as bearing none
    # (refuse_untaxed_lines), and every item imported before this went out with no GST.
    sales, purchase = taxes_named(row, "sales_taxes"), taxes_named(row, "purchase_taxes")
    for column, taxes, side in (("sales_taxes", sales, "sales"), ("purchase_taxes", purchase, "purchase")):
        refused = Item.taxes_of_the_other_side(taxes, side)
        if refused:
            raise RowError(column, refused)
    clean(item)
    item.save()
    item.sales_taxes.set(sales)
    item.purchase_taxes.set(purchase)


def _employees(rows, report, options):
    """
    The people, each an employee of a party with the employee role, with
    their department, their manager and their login. Managers are named by
    employee number and may come later in the file: they are set once
    everyone is in. A login is linked to its employee from the start; a
    new one gets a random first password, reported once, never shown on
    the screen.

    No roles. The import takes core.import_records alone, and its file
    gave roles to any login not yet an employee's: a Controller gave
    their own login HR Admin. Roles are given on the Logins screen
    (apps/core/roles.py), and an existing login is linked as the employee
    page links one (users_api.refused_link): holding no more than an
    employee's own, or by whoever may keep it, or linking it would make
    whoever holds it this person, with this person's reports.
    """
    import secrets

    from django.contrib.auth.models import User

    from apps.core.models import Party, PartyRole, PartyRoleAssignment
    from apps.core.users_api import refused_link
    from apps.hr.models import Department, Employee

    made = {}
    managers = []
    for number, row in rows:
        try:
            with transaction.atomic():
                employee_number = required(row, "employee_number")
                if Employee.objects.filter(employee_number=employee_number).exists():
                    raise RowError("employee_number", f"{employee_number!r} already exists.")
                code = row.get("party_code") or employee_number
                party = Party.objects.filter(code=code).first()
                if party is None:
                    party = Party(code=code, name=required(row, "name"), email=row.get("email", ""))
                    clean(party, {"code": "party_code"})
                    party.save()
                elif hasattr(party, "employee_profile"):
                    raise RowError("party_code", f"{code!r} is already an employee.")
                if not party.role_assignments.filter(role=PartyRole.EMPLOYEE).exists():
                    PartyRoleAssignment.objects.create(party=party, role=PartyRole.EMPLOYEE)
                employee = Employee(
                    party=party, employee_number=employee_number, hire_date=date(row, "hire_date"),
                    department=by_code(Department, row, "department", required_=False),
                    job_title=row.get("job_title", ""),
                    uan=row.get("uan", ""), esi_number=row.get("esi_number", ""),
                    work_state=row.get("work_state", "").upper(), gender=row.get("gender", "").lower(),
                )
                clean(employee, {"hire_date": "hire_date", "uan": "uan", "esi_number": "esi_number",
                                 "gender": "gender"})
                if row.get("roles"):
                    raise RowError("roles", "are given on the Logins screen, by someone who holds them; "
                                            "an import gives none.")
                username = row.get("username", "")
                password = None
                if username:
                    user = User.objects.filter(username=username).first()
                    if user is None:
                        password = secrets.token_urlsafe(9)
                        user = User.objects.create_user(username, email=row.get("email", ""),
                                                        password=password,
                                                        first_name=party.name[:150])
                        # Whoever ran the import made it and knows its first password (roles.KeptCredential).
                        from apps.core.roles import KeptCredential, record_credential

                        for kind in (KeptCredential.LOGIN, KeptCredential.PASSWORD, KeptCredential.EMAIL):
                            if kind != KeptCredential.EMAIL or user.email:
                                record_credential(user, kind, options.get("by"))
                    elif Employee.objects.filter(user=user).exists():
                        raise RowError("username", f"{username!r} is already another employee's login.")
                    else:
                        said = refused_link(options.get("by"), user)
                        if said:
                            raise RowError("username", said)
                    employee.user = user
                employee.save()
                _pay_details(employee, row)
                if yes_no(row, "sales_rep", False):
                    from apps.sales.models import SalesRep

                    SalesRep.objects.get_or_create(party=party)
                made[employee_number] = employee
                if password:
                    report.passwords.append((username, password))
                if row.get("manager"):
                    managers.append((number, employee, row["manager"]))
                report.created += 1
        except RowError as error:
            report.refuse(number, error.column, error.message)
        except ValidationError as error:
            report.refuse(number, "", " ".join(error.messages))
    for number, employee, manager_number in managers:
        manager = made.get(manager_number) or Employee.objects.filter(employee_number=manager_number).first()
        if manager is None:
            report.refuse(number, "manager", f"no employee {manager_number!r}, here or already in.")
            continue
        employee.manager = manager
        try:
            with transaction.atomic():
                employee.save()
        except ValidationError as error:
            report.refuse(number, "manager", " ".join(error.messages))


# The reference the opening-balances entry carries, by which a second run finds the first (and an
# asset brought in as an opening balance, whether its accounts came in this way already: O466).
from apps.accounting.models import OPENING_BALANCES_REFERENCE as OPENING_BALANCES  # noqa: E402


def _opening_stock(rows, report, options):
    """One posted adjustment a warehouse: Dr inventory / Cr the opening-balance account."""
    from apps.inventory.adjustments import AdjustmentReason, StockAdjustment, StockAdjustmentLine
    from apps.inventory.bins import StorageBin
    from apps.inventory.models import Item, Warehouse

    reason = AdjustmentReason.objects.filter(code=options["reason"]).first()
    if reason is None:
        report.refuse(0, "--reason", f"no adjustment reason {options['reason']!r}: make one, "
                      "posting to the opening-balance account, first.")
        return
    # The other side is the account the books opened against, or it never clears (O530).
    opening = options["opening_account"]
    if reason.account_id != opening.pk:
        report.refuse(0, "--reason", f"adjustment reason {reason.code} posts to {reason.account.code}, not to the "
                      f"opening-balance account ({opening.code}) the books opened against: point the reason at "
                      "that account, or name a reason that posts to it.")
        return
    on = options["opened_on"]
    by_warehouse = {}
    for number, row in rows:
        try:
            with transaction.atomic():
                item = by_code(Item, row, "sku", field_name="sku")
                warehouse = by_code(Warehouse, row, "warehouse")
                # At the places the line keeps, read off it: read at six into a four-place line, 1.234567 kg passed
                # the reading and was refused later by the line's own field, in its words rather than the file's.
                quantity = decimal(row, "quantity", required_=True,
                                   places=StockAdjustmentLine._meta.get_field("quantity").decimal_places)
                if quantity <= 0:
                    raise RowError("quantity", "must be above nothing.")
                cost = decimal(row, "unit_cost", places=8, required_=True)
                if cost < 0:
                    raise RowError("unit_cost", "cannot be below nothing.")
                lot = _opening_lot(item, row)
                # Where on the shelf (the review panel's stores seat): without it every opening pallet was
                # somewhere in the warehouse and the first pick list could name no bin.
                place = by_code(StorageBin, row, "bin", required_=False, warehouse=warehouse)
                if place is not None and not place.is_pickable:
                    raise RowError("bin", f"{place.code} groups other bins rather than holding stock; name one of "
                                          "the places inside it.")
                # Opening stock is what credited the opening-balance account, whichever reason said so.
                once_only(
                    f"Opening stock of {item.sku} in {warehouse.code}" + (f", lot {lot.code}" if lot else "")
                    + (f", bin {place.code}" if place else ""),
                    StockAdjustment.objects.filter(
                        lines__item=item, lines__lot=lot, lines__bin=place, warehouse=warehouse,
                        reason__account_id=reason.account_id, posted=True,
                        voided_at__isnull=True).order_by("pk"),
                    "Void that adjustment to bring a corrected figure in.", column="sku")
                if warehouse.pk not in by_warehouse:
                    by_warehouse[warehouse.pk] = StockAdjustment.objects.create(
                        adjustment_date=on, warehouse=warehouse, reason=reason,
                        memo=options.get("memo") or "Opening stock")
                line = StockAdjustmentLine(
                    adjustment=by_warehouse[warehouse.pk], item=item, uom=item.uom,
                    quantity=quantity, unit_cost=cost, lot=lot, bin=place)
                clean(line, {"unit_cost": "unit_cost", "lot": "lot", "bin": "bin"})
                line.save()
                report.created += 1
        except RowError as error:
            report.refuse(number, error.column, error.message)
        except ValidationError as error:
            report.refuse(number, "", " ".join(error.messages))
    if report.errors:
        return
    for adjustment in by_warehouse.values():
        try:
            # The cut-over's position, tied to the trial balance it opens: no approval above a limit asked (g105).
            adjustment.post(opening_stock=True)
        except ValidationError as error:
            report.refuse(0, "", f"{adjustment.warehouse}: " + " ".join(error.messages))


def _opening_lot(item, row):
    """
    The lot a row of opening stock is, with the dates it carries: first expired, first out picks by them, and a lot
    brought in with none was picked last whatever its age. One lot is one expiry, in every row and warehouse it is in.
    """
    from apps.inventory.tracking import Lot

    expires_on = date(row, "expires_on", required_=False)
    made_on = date(row, "manufactured_on", required_=False)
    if not row.get("lot"):
        if expires_on or made_on:
            raise RowError("expires_on" if expires_on else "manufactured_on",
                           "is a lot's date: name the lot it belongs to.")
        return None
    if expires_on and made_on and expires_on < made_on:
        raise RowError("expires_on", f"{expires_on:%d %b %Y} is before the lot was made, {made_on:%d %b %Y}.")
    lot = Lot.objects.filter(item=item, code=row["lot"]).first()
    if lot is None:
        lot = Lot(item=item, code=row["lot"], expires_on=expires_on, manufactured_on=made_on)
        clean(lot, {"code": "lot"})
        lot.save()
        return lot
    for column, given, kept in (("expires_on", expires_on, lot.expires_on),
                                ("manufactured_on", made_on, lot.manufactured_on)):
        if given is not None and given != kept:
            raise RowError(column, f"lot {lot.code} of {item.sku} is already on file with "
                                   + (f"{kept:%d %b %Y}" if kept else "none") + "; one lot has one date.")
    return lot


def _open_document(row, options, side):
    """An invoice still owed, or a bill still owing, against the opening-balance account."""
    from apps.core.models import Company, Currency, Party, PaymentTerms

    company = Company.get()
    against = options["opening_account"]  # the books' setting, never the flag (O530)
    role = "customer" if side == "sales" else "vendor"
    party = by_code(Party, row, role, role_assignments__role=role)
    amount = decimal(row, "amount", places=2, required_=True)
    if amount <= 0:
        raise RowError("amount", "must be above nothing; enter a credit as a credit note.")
    on = date(row, "date")
    # Still owed on the day the books opened, so raised on or before it (O541): the one check, asked of the row.
    opening_position("open_invoices" if side == "sales" else "open_bills", options, dated=on)
    terms = by_code(PaymentTerms, row, "payment_terms", required_=False) or party.payment_terms
    currency = by_code(Currency, row, "currency", required_=False) or party.default_currency
    rated_on(currency, on)
    reference = required(row, "reference")
    memo = f"Opening balance: {reference}"
    if side == "sales":
        from apps.sales.models import Invoice, InvoiceLine

        account = company.default_receivable_account
        if account is None:
            raise RowError("", "the company has no default receivable account.")
        once_only(f"{party.code}'s invoice {reference!r}",
                  Invoice.objects.filter(customer=party, reference=reference).order_by("pk"),
                  "Credit it in full to bring a corrected figure in under another reference.",
                  column="reference")
        document = Invoice.objects.create(
            customer=party, invoice_date=on, reference=reference, receivable_account=account,
            currency=currency, payment_terms=terms, is_opening_balance=True)
        InvoiceLine.objects.create(invoice=document, description=memo, quantity=Decimal("1"),
                                   unit_price=amount, revenue_account=against)
    else:
        from apps.purchasing.models import Bill, BillLine

        account = company.default_payable_account
        if account is None:
            raise RowError("", "the company has no default payable account.")
        once_only(f"{party.code}'s bill {reference!r}",
                  Bill.objects.filter(vendor=party, reference=reference).order_by("pk"),
                  "Debit it in full to bring a corrected figure in under another reference.",
                  column="reference")
        document = Bill.objects.create(
            vendor=party, bill_date=on, reference=reference, payable_account=account,
            currency=currency, payment_terms=terms, is_opening_balance=True)
        BillLine.objects.create(bill=document, description=memo, quantity=Decimal("1"),
                                unit_price=amount, expense_account=against)
    document.post(memo=memo) if side == "sales" else document.post(memo=memo, apply_prepayments=False)
    # The rate the old books held it at, when the file says (an exit export always does): it posts at its day's
    # rate in the rate table, and a different one would put another base on the control account than the books
    # it came from held. Refused, naming both, rather than read and dropped.
    booked = decimal(row, "exchange_rate", places=8)
    if booked is not None and booked != (document.exchange_rate or Decimal("1")):
        raise RowError("exchange_rate", f"the old books held it at {booked}; it posts at {document.exchange_rate}, "
                                        f"the rate for {currency.code if currency else 'its currency'} on {on}. "
                                        "Enter that day's rate first, or correct the row.")


# The kinds that post the opening position, with what each says while the books have no opening day.
# run() asks opening_position() for every one before its handler is called, and hands the handler the
# day and the account the setting gives, never the flags: opening stock took its own --date, and came
# in on the 10th into books that opened on the 1st (O529), and open invoices any --against (O530).
POSTS_THE_OPENING_POSITION = {
    "opening_stock": "Set the day the books opened (Settings, Books opening) first: opening stock is what "
                     "was counted on it.",
    "open_invoices": "set the day the books opened (Settings, Books opening) first: what is still owed "
                     "stands against the account set there.",
    "open_bills": "set the day the books opened (Settings, Books opening) first: what is still owing "
                  "stands against the account set there.",
    "opening_balances": "Set the day the books opened (Settings, Books opening) first: "
                        "opening balances are dated it.",
    "fixed_assets": "set the day the books opened (Settings, Books opening) first: the "
                    "register stands at it, and each asset posts its opening balance on it.",
    "open_receipts": "set the day the books opened (Settings, Books opening) first: goods received not billed "
                     "stand against the account set there.",
}


# What a row dated after the opening day is, and where it goes instead (opening_position, O541).
RAISED_SINCE = {
    "open_invoices": "an invoice raised since is a sale in the new books, not part of the opening position. "
                     "Enter it as an invoice (Sales, Invoices), or correct the date.",
    "open_bills": "a bill raised since is a purchase in the new books, not part of the opening position. "
                  "Enter it as a bill (Purchasing, Bills), or correct the date.",
    "open_receipts": "goods received since are received in the new books, not part of the opening position. "
                     "Receive them against the order (Purchasing, Goods in), or correct the date.",
}


def opening_position(kind, options, dated=None):
    """
    The day the books opened and the account they opened against, from accounting's books setting:
    {"opened_on", "opening_account"}. The setting is the one place either is kept, so the opening
    position is one day's, whichever file brings a part of it in. A date given with the import is
    only a second look, refused if it disagrees, and so is an account: open invoices took any
    --against, and receivables set against share capital left the opening-balance account
    holding what it was never credited with (O530).

    `dated` is the day a row of the file gives its own document (an open invoice, an open bill): on or
    before the opening day, or it was not owed on that day and is refused, naming both days (O541). A
    document raised on the opening day itself under the old system is part of that day's position.
    """
    from apps.accounting.models import BooksOpening
    from apps.core.models import to_date

    books = BooksOpening.get()
    if books is None:
        raise RowError("--date", POSTS_THE_OPENING_POSITION[kind])
    given = to_date(options.get("date")) if options.get("date") else None
    if given is not None and given != books.opened_on:
        raise RowError("--date", f"{given} is not the day the books opened ({books.opened_on}); the books "
                       "setting says when, and the import follows it.")
    against = str(options.get("against") or "").strip()
    if against and against != books.opening_account.code:
        raise RowError("--against", f"{against} is not the opening-balance account ({books.opening_account.code}) "
                       "the books opened against (Settings, Books opening): leave --against out, or give that one.")
    if dated is not None and dated > books.opened_on:
        raise RowError("date", f"{dated} is after the day the books opened ({books.opened_on}): {RAISED_SINCE[kind]}")
    return {"opened_on": books.opened_on, "opening_account": books.opening_account}


def _opening_balances(rows, report, options):
    """One posted journal entry; it must balance, and leave the documented accounts alone."""
    from apps.accounting.models import Account, JournalEntry, JournalLine
    from apps.core.models import Company

    from apps.assets.models import AssetCategory

    company = Company.get()
    documented = {
        account.pk: why for account, why in (
            (company.default_receivable_account, "open invoices"),
            (company.default_payable_account, "open bills"),
            (company.default_inventory_account, "opening stock"),
            (company.grni_account, "receipts and bills"),
        ) if account is not None
    }
    # The fixed assets come in as the register (each posts its own opening balance), not as a balance.
    for pair in AssetCategory.objects.values_list("asset_account_id", "accumulated_account_id"):
        documented.update({pk: "the fixed-asset register" for pk in pair if pk})
    on = options["opened_on"]
    try:
        once_only("The opening balances",
                  JournalEntry.objects.filter(reference=OPENING_BALANCES, posted=True, reverses__isnull=True,
                                              reversed_by__isnull=True).order_by("pk"),
                  "Reverse that entry from the journal to bring a corrected file in.")
    except RowError as error:
        report.refuse(0, error.column, error.message)
        return
    entry = JournalEntry.objects.create(date=on, reference=OPENING_BALANCES,
                                        memo=options.get("memo") or "Opening balances")
    debits = credits = Decimal("0")
    for number, row in rows:
        try:
            with transaction.atomic():
                account = by_code(Account, row, "account")
                if account.pk in documented:
                    raise RowError("account", f"{account.code} is brought in as "
                                   f"{documented[account.pk]}, not as a balance.")
                debit = decimal(row, "debit", places=2) or Decimal("0")
                credit = decimal(row, "credit", places=2) or Decimal("0")
                if debit < 0 or credit < 0 or (debit and credit) or not (debit or credit):
                    raise RowError("debit", "give one of debit or credit, above nothing.")
                JournalLine.objects.create(entry=entry, account=account, debit=debit, credit=credit,
                                           description=row.get("description", "")[:255])
                debits += debit
                credits += credit
                report.created += 1
        except RowError as error:
            report.refuse(number, error.column, error.message)
    if report.errors:
        return
    if debits != credits:
        report.refuse(0, "", f"debits come to {debits} and credits to {credits}; "
                      "the opening balances must balance.")
        return
    try:
        entry.post()
    except ValidationError as error:
        report.refuse(0, "", " ".join(error.messages))


def _customer_rep(row, options):
    """Whose customer a party is: a rep sees their own and nobody else's."""
    from apps.core.models import Party, PartyRole
    from apps.hr.models import Employee
    from apps.sales.models import CustomerProfile, SalesRep

    customer = by_code(Party, row, "customer", role_assignments__role=PartyRole.CUSTOMER)
    employee = by_code(Employee, row, "rep", field_name="employee_number")
    if not SalesRep.objects.filter(party=employee.party, is_active=True).exists():
        raise RowError("rep", f"{employee.employee_number} is not a sales rep (sales_rep yes "
                              "in the employees file).")
    profile = CustomerProfile.objects.filter(party=customer).first() or CustomerProfile(party=customer)
    profile.sales_rep = employee.party
    profile.save()


def _shipment_history(row, options):
    """A month the old system shipped an item from a warehouse, for the forecast; run again to correct it."""
    from apps.inventory.models import Item, Warehouse
    from apps.core.models import update_or_create_held
    from apps.planning.history import ShipmentHistory, parse_month

    item = by_code(Item, row, "sku", field_name="sku")
    warehouse = by_code(Warehouse, row, "warehouse")
    month = parse_month(required(row, "month"))
    if month is None:
        raise RowError("month", f"{row['month']!r} is not a month; give it as YYYY-MM.")
    quantity = decimal(row, "quantity", places=4, required_=True)
    if quantity < 0:
        raise RowError("quantity", "Shipped less returned is nothing or more.")
    update_or_create_held(ShipmentHistory, item=item, warehouse=warehouse, month=month,
                                             defaults={"quantity": quantity, "note": row.get("note", "")})


PER_ROW = {
    "accounts": _account,
    "shipment_history": _shipment_history,
    "parties": _party,
    "items": _item,
    "customer_reps": _customer_rep,
    "open_invoices": lambda row, options: _open_document(row, options, "sales"),
    "open_bills": lambda row, options: _open_document(row, options, "purchasing"),
    **CUTOVER_PER_ROW,
}
# The kinds that bring the opening position in; each asks once_only() before it writes
# (audit_invariants, "opening kind brought in twice").
OPENING = {"opening_stock": _opening_stock, "open_invoices": _open_document, "open_bills": _open_document,
           "opening_balances": _opening_balances, **CUTOVER_OPENING}
WHOLE_FILE = {"employees": _employees, "opening_stock": _opening_stock,
              "opening_balances": _opening_balances, **CUTOVER_WHOLE_FILE}


def run(kind, text, *, commit=False, user=None, **options):
    """Bring in one file of `kind`; a Report of what it did or would do. What is kept says `user` made it."""
    if kind not in KINDS:
        raise ValueError(f"{kind!r} is not one of {', '.join(KINDS)}.")
    report = Report(kind=kind)
    rows = list(enumerate(read(text), start=2))  # row 1 is the header
    report.rows = len(rows)
    options = {**options, "by": user}  # who brings it in: links a login only as they may (employees)
    refused = None
    with transaction.atomic(), stamped_by(user):
        if kind in OPENING:
            # One opening import at a time, held from before once_only() asks to the commit: two at
            # once (the double click once_only names) each read "not yet in" and both committed, the
            # bank 5,00,000 from a 2,50,000 file (review of O280, O313). The company row is the one
            # every opening kind shares.
            from apps.core.models import Company, lock_rows

            lock_rows(Company.get())
        if kind in POSTS_THE_OPENING_POSITION:
            try:
                position = opening_position(kind, options)
            except RowError as error:
                refused = error
            else:
                # The flags are not handed on: a handler has only what the setting says.
                options = {key: value for key, value in options.items()
                           if key not in ("date", "against")} | position
        if refused is not None:
            # Said where the kind says everything else: by row where each row is its own record.
            for number in ([number for number, _row in rows] if kind in PER_ROW and rows else [0]):
                report.refuse(number, refused.column, refused.message)
        elif kind in PER_ROW:
            for number, row in rows:
                try:
                    with transaction.atomic():
                        PER_ROW[kind](row, options)
                        report.created += 1
                except RowError as error:
                    report.refuse(number, error.column, error.message)
                except ValidationError as error:
                    report.refuse(number, "", " ".join(error.messages))
        else:
            WHOLE_FILE[kind](rows, report, options)
        if report.errors or not commit:
            transaction.set_rollback(True)
            report.passwords = []  # nothing was kept, so no login has them
        else:
            report.committed = True
    return report
