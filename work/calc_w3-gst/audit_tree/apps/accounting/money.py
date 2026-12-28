"""
Where money is paid from, or into.

Money moves through a bank, a cash box, a card or an overdraft: an
account marked as holding money (`Account.holds_money`), and still in
use. Nothing else. A claim paid "from" travel expense debited and
credited the same account, and the books said nothing was paid; a
payment "through" the receivable left the customers' ledger disagreeing
with the books for good; inventory, work in progress and the tax
accounts are no better, and an exclusion list misses whichever comes
next. So the mark says what is money, and nothing unmarked is.

The other side holds too. What is owed, what is held and what is taxed
are each kept on an account of their own: an invoice's receivable, a
bill's payable, the company's and the tax settings never name an
account that holds money, or the two would share one balance and
neither could be read.
"""

from django.core.exceptions import ValidationError


def hold_money_account(account):
    """
    `account`, held against being unmarked as money while the caller moves
    money through it, and read again once held (O16).

    Unmarking takes the account FOR UPDATE and then asks whether anything
    is posted to it (Account._check_money); a payment read "holds money"
    unlocked, and an account was unmarked as a payment posted through it:
    both went through, and a payment's money sat on an account that is not
    money. Held FOR SHARE, which payments through one bank take together
    and an unmarking waits for: a payment never waits on another, and the
    second of a payment and an unmarking reads what the first did.
    PostgreSQL only: SQLite takes no row locks, and serialises its writers.
    """
    from django.db import connection, transaction

    if not transaction.get_connection().in_atomic_block:
        # Held outside a transaction, the lock ends with the statement: TdsChallan.pay asked here
        # before its transaction opened, and paid through a bank unmarked meanwhile (review F4).
        raise RuntimeError("hold_money_account() outside a transaction holds nothing.")
    from apps.core.models import DocumentNumbering, in_a_transaction_it_opened

    if in_a_transaction_it_opened():
        # The company's numbering row first (O257): money moved through a bank is a payment, which numbers,
        # and the numbering row is the first lock of a transaction that numbers. A payment saved and posted in
        # one transaction shared its bank here, then asked for the numbering row as it posted, after it.
        DocumentNumbering.hold()
    if connection.vendor == "postgresql":
        table = connection.ops.quote_name(account._meta.db_table)
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT 1 FROM {table} WHERE id = %s FOR SHARE", [account.pk])
    account.refresh_from_db(fields=["holds_money", "is_active"])
    return account


def refuse_as_money_account(account, field="bank_account"):
    """
    Refused, beside `field`, unless money may move through `account`.

    Inside a transaction, where money is moved, asked of the account as held
    (hold_money_account). Outside one, as a draft is saved, only read: that
    decides nothing, and the move asks again inside its own transaction.
    """
    from apps.core.models import in_a_transaction_it_opened

    if account is None:
        return
    if account.pk is not None and in_a_transaction_it_opened():
        hold_money_account(account)
    elif account.pk is not None:
        account.refresh_from_db(fields=["holds_money", "is_active"])
    if not account.holds_money:
        raise ValidationError({field: [
            f"{account} is not a bank, cash or card account; money is paid from one, and into one."]})
    if not account.is_active:
        raise ValidationError({field: [f"{account} is no longer in use."]})


def refuse_money_kept_as(record, *fields, changed_only=True):
    """
    Refused, beside the field, where `record` keeps something other than
    money (what is owed, held or taxed) on an account that holds money.
    `changed_only`: as it is set, not every later save of it. The accounts
    are read afresh: what one is may have changed since it was named.
    """
    from .models import Account

    stored = {}
    if changed_only and record.pk:
        attnames = [record._meta.get_field(name).attname for name in fields]
        stored = type(record).objects.filter(pk=record.pk).values(*attnames).first() or {}
    asked = {}
    for name in fields:
        attname = record._meta.get_field(name).attname
        account_id = getattr(record, attname)
        if account_id is not None and not (changed_only and stored.get(attname) == account_id):
            asked[name] = account_id
    money = {account.pk: account for account in Account.objects.filter(pk__in=asked.values(), holds_money=True)}
    for name, account_id in asked.items():
        if account_id in money:
            raise ValidationError({name: [
                f"{money[account_id]} is a bank, cash or card account; the "
                f"{record._meta.get_field(name).verbose_name} is an account of its own, not where the "
                "money is."]})


def settings_fields(model):
    """`model`'s settings naming an account for something other than money."""
    from .models import Account

    return [field.name for field in model._meta.concrete_fields
            if field.is_relation and field.related_model is Account and field.name != "default_bank_account"]


def settings_models():
    from apps.core.models import Company

    from .models import Tax
    from .tds import TdsSection

    return (Company, TdsSection, Tax)


def purposes_kept_on(account):
    """What the settings keep on `account`, in words ('' for nothing): it is not then money."""
    for model in settings_models():
        for name in settings_fields(model):
            named = model.objects.filter(**{name: account}).first()
            if named is not None:
                return f"{model._meta.get_field(name).verbose_name} of {named}"
    return ""


# The company's settings naming an account a customer or vendor owes or is owed on, besides each side's control
# accounts: money paid or taken up front, and what a transporter owes for goods short on the weighbridge.
TRADE_SETTINGS = ("default_receivable_account", "default_payable_account", "vendor_prepayment_account",
                  "customer_deposit_account", "claims_recoverable_account")


def trade_accounts():
    """
    The ids of the accounts customers and vendors owe or are owed on: every account a posted invoice or bill sits
    on and the company's defaults (each registered balance side's control accounts, so accounting imports neither
    trading module), and the company's accounts for money paid or taken up front.
    """
    from apps.core.models import Company

    from .balances import SIDES

    ids = set()
    for side in SIDES.values():
        ids |= set(side.control_accounts().values_list("pk", flat=True))
    company = Company.objects.order_by("pk").first()
    if company is not None:
        ids |= {getattr(company, f"{name}_id") for name in TRADE_SETTINGS} - {None}
    return ids


def accounts_a_payment_may_settle(user, staff=False):
    """
    The accounts a payment `user` books may stand against: what Money paid's Settles picker offers, and what
    refuse_what_a_payment_may_not_settle() accepts, from this one place (review of hr0).

    A payment settles what somebody owes or is owed. Never income or expense, which it neither earns nor spends,
    nor the books' opening account, the position the books started from (money paid against it in the year was
    read as part of that position by the cash flow, and never as an outflow), nor money. What customers and
    vendors owe or are owed is anyone's who may record a payment. Anything else, net pay payable, staff advances,
    a statutory due, a provision, is a journal entry through the bank by another name: booked by whoever may post
    journal entries, as payroll is posted and a leaver's settlement paid. The AP Manager, who may not post a
    journal, could book Dr Inventory or Dr Sales / Cr Bank, and pay any employee's net pay, from Money paid.

    `staff`: for one of the staff (in the employee role and no other), who are owed nothing on a trade account.
    """
    from .models import Account, AccountType, BooksOpening

    accounts = Account.objects.filter(is_active=True, holds_money=False).exclude(
        account_type__in=[AccountType.INCOME, AccountType.EXPENSE])
    books = BooksOpening.get()
    if books is not None:
        accounts = accounts.exclude(pk=books.opening_account_id)
    trade = trade_accounts()
    if staff:
        accounts = accounts.exclude(pk__in=trade)
    if not user.has_perm("accounting.post_journalentry"):
        accounts = accounts.filter(pk__in=trade)
    return accounts


def staff_only(party):
    """In the employee role and neither customer nor vendor: one of the staff, and nothing else to the company."""
    from apps.core.models import PartyRole

    roles = set(party.role_assignments.values_list("role", flat=True))
    return PartyRole.EMPLOYEE in roles and not roles & {PartyRole.CUSTOMER, PartyRole.VENDOR}


def refuse_what_a_payment_may_not_settle(user, party, account):
    """
    Refused, beside counterpart_account, unless `user` may book a payment to `party` against `account` (None: the
    company's receivable or payable, which Payment.save() fills in). Asked by the payments API as a draft is made
    or changed, and of a bank rule's payment as it is kept and as it is accepted; payroll's own payments name their
    accounts themselves.

    `user` None: only what nobody may, for a setting kept to be done later by whoever accepts it (a bank rule),
    who is asked again then.
    """
    from .models import AccountType, BooksOpening

    staff = party is not None and staff_only(party)
    if account is None:
        if staff:
            raise ValidationError({"counterpart_account": [
                f"{party.name} is one of the staff, and owed nothing on what vendors or customers are: say what it "
                "settles (net pay payable for pay or a leaver's settlement, staff advances for an advance)."]})
        return
    if user is not None and accounts_a_payment_may_settle(user, staff=staff).filter(pk=account.pk).exists():
        return
    books = BooksOpening.get()
    if account.account_type in (AccountType.INCOME, AccountType.EXPENSE):
        why = (f"{account} is {'income' if account.account_type == AccountType.INCOME else 'an expense'}: a "
               "payment settles what somebody owes or is owed. Post a journal entry for anything else.")
    elif books is not None and account.pk == books.opening_account_id:
        why = (f"{account} holds the position the books opened on; money paid or received in the year is not "
               "part of it.")
    elif account.holds_money or not account.is_active:
        why = f"{account} is money, or no longer in use: a payment settles what somebody owes or is owed."
    elif staff and account.pk in trade_accounts():
        why = (f"{party.name} is one of the staff, and owed nothing on {account}: net pay payable for pay or a "
               "leaver's settlement, staff advances for an advance.")
    elif user is None:
        return
    else:
        why = (f"Booked against {account}, a payment is a journal entry through the bank, and is booked by "
               "whoever may post journal entries. Customers and vendors are paid against what they owe or are owed.")
    raise ValidationError({"counterpart_account": [why]})
