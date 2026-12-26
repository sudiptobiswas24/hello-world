import calendar
import contextlib
import contextvars
import datetime
import re
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone


class TimeStampedModel(models.Model):
    """Abstract base giving every model a created/updated timestamp."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Extensible(models.Model):
    """A record that takes the keeper's custom fields (customfields.py), in `extra`."""

    # db_default too: a row written by a migration's older model, which knows no `extra`, still gets {}.
    extra = models.JSONField(default=dict, db_default={}, blank=True, help_text="The custom fields' values, by key.")

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        from .customfields import check_extra

        self.extra = check_extra(self._meta.label_lower, self.extra)
        super().save(*args, **kwargs)


class AuditModel(TimeStampedModel):
    """
    Abstract base for anything that needs a who-changed-it trail, not just a
    when-changed-it one. created_by/updated_by are set by the view/admin
    layer (see apps/core/audit.py), never inferred here.
    """

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        abstract = True

    def write_past_its_guard(self, fields, flag="_writing", save=None):
        """
        Save `fields` (and updated_at) past this record's own save() guard, which lets a write through while
        `flag` is set: a posted record's status moving on, a decision recorded. The flag is set for this one save
        and cleared however it ends; left set, the next save of the object would pass the guard too. One copy:
        twenty hand copies in eighteen modules each wrote it (the redundant-code audit of 16 November, M7-M9), and
        audit_invariants (guard_bypasses_by_hand) reports a thirteenth. `save`: the save to call, where a line
        goes round its own (super().save).
        """
        setattr(self, flag, True)
        try:
            (save or self.save)(update_fields=[*fields, "updated_at"])
        finally:
            setattr(self, flag, False)


def prefetched(instance, relation):
    """Whether `relation` was prefetched on `instance`, so reading it costs nothing."""
    return relation in getattr(instance, "_prefetched_objects_cache", {})


# Per-request memo for Company.get(): None outside a request.
_COMPANY = contextvars.ContextVar("company_for_this_request", default=None)


def row_lock_query(model, pk, no_key=True):
    """
    The query that locks one row, and only that row.

    Without the model's ordering: an ordering through a relation joins its
    table, PostgreSQL will not lock the nullable side of an outer join, and
    on an inner join it locks the related row as well. Closing a complaint,
    whose actions sort by their alert, failed there and nowhere else:
    SQLite takes no row locks at all.

    `no_key`: FOR NO KEY UPDATE, the lock the row's own UPDATE takes. It
    keeps out another change of the row, and not a row elsewhere that is
    being written with a key pointing at this one. The default (O257): a
    lock that only serialises a decision takes it, because PostgreSQL's
    deferred foreign-key checks take FOR KEY SHARE on every row an insert
    references at COMMIT, which FOR UPDATE makes wait. A transaction that
    held the numbering row to its commit and referenced an account then
    deadlocked with a posting that held that account FOR UPDATE and asked
    for a number. FOR UPDATE (no_key=False) only where the row is deleted
    or its key changes: lock_rows(..., deleting=True).
    """
    # Every row lock comes after the company's numbering row (O257), whatever the model: it is held to commit by
    # whatever takes a number, and taken after any other row a transaction holds, it waited for a row whose
    # holder then wanted it. lock_rows(), lock_in_turn(), @serialised, lock_for_change() and
    # hold_what_it_names_first() all lock through here, and the compiler holds it before this query as before
    # every select_for_update() (apps.core.apps.numbering_before_a_lock, O382). The cost, decided: every
    # transaction that locks a row runs one at a time across the plant; two postings at once wait for each
    # other, and a long one (a pay run, the demo) holds the rest for its length.
    return model._base_manager.select_for_update(no_key=no_key).filter(pk=pk).order_by().values_list(
        "pk", flat=True)


# The lock order: every path that holds more than one of these rows takes
# them first to last, whichever of them it needs, and nothing takes an
# earlier one once it holds a later one. Two paths taking the same two rows
# the other way round wait for each other, and PostgreSQL ends one of them
# as a deadlock: a customer return holding the order while it credited the
# invoice, and a credit note on that invoice holding it while it reached
# for the order, did exactly that (O137).
#
# The order itself is apps.core.lock_order.LOCK_ORDER, and under tests a
# sentinel holds every transaction to it; this is it in words (O229):
#
#   1. a purchase order, then a sales order (a drop-ship receipt ships the
#      customer's order);
#   2. an order's lines;
#   3. the customer whose credit limit is weighed, then a payment it made or
#      is paid, the person it is from or for (O374), the account it moves
#      money through, then what a payment pays in payroll (a bank file,
#      its transfers, the slips);
#   4. the documents that move against an order: receipts, then deliveries
#      (a drop-ship receipt makes the delivery), then bills, then invoices,
#      each before the return or the note that corrects it;
#   5. those documents' lines;
#   6. the stock they move;
#   7. the accounting period an entry posts into.
#
# A document names its order(s) in locked_before_it(), and a note the
# document it corrects after them; its posting and correcting methods are
# @serialised(..., held_first=True), which takes them before the document,
# and an edit through the API takes them the same way (lock_for_change).
# An order line names its order(s) the same way. locked_before_it() lists
# its rows in this order and they are taken in turn (lock_in_turn).
# lock_rows() sorts what one call takes by the lock order's rank, then key
# (O371): models ranked nowhere come after the ranked ones, by name. Sorted
# by name, as it once was, it took an account before the payment that moves
# money through it, and an invoice ("sales.invoice") before its order.


def lock_rows(*instances, refresh=True, deleting=False):
    """
    Hold these rows until the transaction ends, in one fixed order, and
    re-read them.

    For a decision that reads two documents and writes a third: an
    allocation reads what is left on the payment and what is due on the
    invoice. Ordered by the lock order's rank, then key, so two
    transactions that need the same rows take them in the same sequence
    instead of each holding one and waiting for the other.

    Re-read, because the object in hand was read before the lock: a
    material issue waiting on its work order while the order closed
    still held "released", and posted into a closed run.

    FOR NO KEY UPDATE, which a foreign-key check of a row inserted
    elsewhere does not wait on (row_lock_query); `deleting=True` takes FOR
    UPDATE, for a row about to be deleted, which such a check must wait on.

    The first row lock of a transaction takes the company's numbering row
    first (DocumentNumbering.hold(), which the compiler takes before every
    select_for_update(): apps.core.apps.numbering_before_a_lock, O382),
    whatever the model, and later locks find it held (O257). So every transaction that
    locks a row runs one at a time across the plant: two postings at once
    wait for each other, and a long one (a pay run, the demo) holds the
    rest for its length. Decided, for one plant: any narrower rule kept
    missing a path that held some other row before it numbered.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("lock_rows() outside a transaction locks nothing.")
    from .lock_order import RANK

    # By the lock order's rank, then key; models it ranks nowhere after those it ranks, by name. Sorted by
    # name alone, lock_rows(payment, account) took the account first, against the rank O258 gave it.
    for instance in sorted((i for i in instances if i is not None and i.pk is not None),
                           key=lambda i: (RANK.get(i._meta.label_lower, len(RANK)), i._meta.label_lower, i.pk)):
        list(row_lock_query(type(instance), instance.pk, no_key=not deleting))
        if refresh:
            instance.refresh_from_db()


def hold_apart(what, key):
    """
    One transaction at a time for `what` and `key` (a whole number, such as a row's key), held to the
    transaction's end, without the company's numbering row: a PostgreSQL advisory lock (O693).

    For a guard whose only rival is another call of its own, where lock_rows() would queue it behind
    every posting too, since a row lock takes the numbering row first (O257). A station's PIN sign-in
    counts each guess before the next is weighed, and waited a pay run's length to do it, then was told
    "busy". It cannot close a cycle with the numbering row's order only while what holds it takes no
    row lock of its own after it and nothing that holds the numbering row asks for it: say so where it
    is used. Elsewhere it holds nothing, as select_for_update() holds nothing on SQLite.
    """
    import zlib

    connection = transaction.get_connection()
    if not connection.in_atomic_block:
        raise RuntimeError("hold_apart() outside a transaction holds nothing.")
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        # Two int4 keys: what, by a stable hash of its name (Python's hash() changes with each process), and key.
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [zlib.crc32(what.encode()) & 0x7FFFFFFF, int(key)])


def in_a_transaction_it_opened(using=None):
    """
    Inside an atomic block the code opened. In production that is any atomic block; under a
    TestCase the test's own block is open around everything, and alone it counts as none, as the
    lock-order sentinel counts it. A choice of whether to lock made on in_atomic_block took a lock
    in every test that production would only have read (accounting.money, g22 gate).
    """
    return any(not getattr(block, "_from_testcase", False)
               for block in transaction.get_connection(using).atomic_blocks)


def lock_in_turn(rows):
    """Hold `rows` in the order given, each before the next: the lock order above, not the models' names."""
    for row in rows:
        lock_rows(row, refresh=False)


def hold_with_what_they_draw(documents):
    """
    Hold `documents`, and the rows of their own model each names in locked_before_it() (the
    deposits an invoice draws down, the prepayments a bill does), together in key order.

    For a return, which holds the invoices or bills it corrects before the goods come back: each
    one's note then holds what it draws before it, so that must be held here too. Holding only
    the documents, a return against an invoice that drew an advance took the advance after the
    stock (the g22 month). What they draw was made before them, so key order puts it first. Their
    orders are the caller's, held before this.
    """
    documents = list(documents)
    drawn = [row for document in documents for row in document.locked_before_it() if type(row) is type(document)]
    lock_rows(*documents, *drawn, refresh=False)


def as_it_would_be(instance, incoming):
    """
    A copy of `instance` naming the documents an edit's `incoming` fields
    would move it to, for locked_before_it(): the stored row names only the
    one it leaves. Two edits moving lines between two draft orders the
    opposite ways each held the order the line left and the line, then
    reached for the other order in save() (O175).
    """
    if not incoming:
        return instance
    moved = type(instance)(**{field.attname: getattr(instance, field.attname)
                              for field in instance._meta.concrete_fields})
    moved._state.adding = False
    for name, value in incoming.items():
        try:
            field = instance._meta.get_field(name)
        except FieldDoesNotExist:
            continue
        if field.concrete and field.many_to_one:
            try:
                setattr(moved, field.attname,
                        None if value in ("", None) else field.target_field.to_python(value))
            except (ValidationError, TypeError):
                continue
    return moved


def _named(rows):
    return {(type(row)._meta.label_lower, row.pk) for row in rows if row is not None and row.pk is not None}


def hold_what_it_names_first(instance, method="locked_before_it", incoming=None, no_key=True):
    """
    Hold the rows `instance`'s `method` names, in turn, then its own row;
    then ask the row as held what it names now, and refuse if that is a
    row not held.

    What it names was read before the lock: an allocation re-pointed to
    another payment at that moment had the old payment held and the new
    one taken after the allocation, against the lock order (O35), and a
    line added to a document as its orders were read had its order taken
    after the document (O168). Once its row is held nothing it names can
    change, so asked again then, the answer is final. Taking what was
    missed then would take it after the row; it is refused, to be done
    again from what is there now.
    """
    named = getattr(as_it_would_be(instance, incoming), method)()
    lock_in_turn(named)
    list(row_lock_query(type(instance), instance.pk, no_key=no_key))
    stored = type(instance)._base_manager.filter(pk=instance.pk).first()
    if stored is None:
        return
    missed = _named(getattr(as_it_would_be(stored, incoming), method)()) - _named(named)
    if missed:
        label, pk = sorted(missed)[0]
        raise ValidationError(
            f"{instance} was changed to name {label.split('.')[-1]} {pk} while this was being done; "
            "nothing was changed. Read it again and do it again.")


def lock_for_change(instance, incoming=None):
    """
    Hold `instance`'s row for a change made from outside its own methods,
    an edit or a delete through the API (apps/core/audit.py), which reads
    it again once this returns.

    First what its own save() holds before writing it, in that order,
    where the model names it in `locked_before_it()`; then the row. Taken
    the other way round, the change would hold the row and wait for the
    rest while a step taking them in save()'s order held the rest and
    waited for the row, and PostgreSQL would end one of them as a
    deadlock: a stoppage corrected as the repair on it is completed, which
    takes the job and then the stoppage.

    `incoming`: the fields the edit sends, so that a document it would
    move the row to is held with the one it leaves (as_it_would_be).

    The row FOR NO KEY UPDATE, the lock its own UPDATE takes anyway, only
    sooner: a second change waits, and a delivery line being written for
    an order line does not.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("lock_for_change() outside a transaction locks nothing.")
    if getattr(instance, "locked_before_it", None) is not None:
        hold_what_it_names_first(instance, incoming=incoming, no_key=True)
    else:
        list(row_lock_query(type(instance), instance.pk, no_key=True))


def serialised(*state, held_first=False):
    """
    Make a method that changes a document's state one at a time per
    document.

    Every posting path reads the document's state, decides, and writes.
    Two people pressing Post on the same invoice at the same moment both
    read "not posted", both decide yes, and both post: receivables went
    to 2,000 for a 1,000 invoice, a payment voided twice took the bank
    below where it started, and a payslip was paid by two payments.
    No single-threaded test can see it; found on PostgreSQL with two
    threads held at the decision.

    This takes the row lock first, then re-reads `state` — the fields
    the method decides on — from what is committed, so the second caller
    waits for the first and then sees what it did. Only those fields are
    re-read: anything else the caller set and has not saved stays as the
    caller left it.

    `held_first`: the rows the document names in locked_before_it(), its
    order or orders, are held before the document itself, by the lock
    order above. For the methods that reach an order while holding the
    document: posting, returning, crediting and debiting. A method name
    instead of True names the method listing them, for a path that reaches
    further than the document's own orders (a return, which corrects every
    invoice that billed what it takes back).
    """
    import functools

    def wrap(method):
        @functools.wraps(method)
        def inner(self, *args, **kwargs):
            with gives_back_its_number(self):
                with transaction.atomic():
                    if self.pk is not None:
                        if held_first:
                            hold_what_it_names_first(
                                self, held_first if isinstance(held_first, str) else "locked_before_it")
                        lock_rows(self, refresh=False)
                        if state:
                            self.refresh_from_db(fields=list(state))
                    return method(self, *args, **kwargs)
        return inner
    return wrap


def numbering_first():
    """
    The company's numbering row, held now (O257): every row lock of a transaction comes after it. A
    select_for_update() takes it of itself (apps.core.apps.numbering_before_a_lock, O382), and a save, a delete
    or a bulk update of a business record does; this is for a lock the ORM does not compile (raw SQL), and for
    a step that must follow the numbering row though it locks nothing yet (an insert another transaction could
    wait on). Outside a transaction the code opened it holds nothing.
    """
    if in_a_transaction_it_opened():
        DocumentNumbering.hold()


def the_one(model, **made_with):
    """
    The one row of a model that keeps one (the company, a module's settings), made with `made_with` if none
    stands yet. One standing is read and nothing held. Two first asks at once each found none and each made one,
    the settings having no unique key to refuse the second and their save()'s "there is one" asked before any
    lock (O625): none found, the numbering row is taken and the question asked again behind it, which the first
    holds from before its insert to its commit.
    """
    row = model.objects.first()
    if row is not None:
        return row
    with transaction.atomic():
        numbering_first()
        return model.objects.first() or model.objects.create(**made_with)


def update_or_create_held(source, defaults=None, create_defaults=None, **lookup):
    """
    QuerySet.update_or_create(), holding the row it finds FOR NO KEY UPDATE (O379). Returns (row, created).

    Django's update_or_create() takes a plain FOR UPDATE, which PostgreSQL's deferred foreign-key check of a
    row inserted elsewhere (FOR KEY SHARE, at COMMIT) waits on: the shape that deadlocked against the company's
    numbering row (O257), which every lock_rows() had left and these six calls had not. Here the row is found
    or made under FOR NO KEY UPDATE, the lock its own UPDATE takes, and updated as Django's would: the fields
    in `defaults`, and the ones a save fills in itself (auto_now). The numbering row is held first, as
    row_lock_query() holds it for every row lock, inside the transaction this opens.

    `source`: a model, its manager or a queryset. audit_invariants (plain_for_update) reports an
    update_or_create( anywhere else in apps/.
    """
    from django.db.models import Field
    from django.db.models.utils import resolve_callables

    queryset = (source._default_manager if isinstance(source, type) else source).all()
    model = queryset.model
    defaults = defaults or {}
    with transaction.atomic(using=queryset.db):
        # Inside its own block: numbering_first() holds nothing outside a transaction the code opened, so taken
        # before the block, a call with none open locked the row without the numbering row first.
        if not getattr(model, "numbering_exempt", None):
            numbering_first()
        row, created = queryset.select_for_update(no_key=True).get_or_create(
            defaults if create_defaults is None else create_defaults, **lookup)
        if created:
            return row, True
        for name, value in resolve_callables(defaults):
            setattr(row, name, value)
        update_fields = set(defaults)
        if model._meta._non_pk_concrete_field_names.issuperset(update_fields):
            # As Django's: the fields a save fills in (auto_now) go with the ones named.
            for field in model._meta.local_concrete_fields:
                if not (field.primary_key or field.__class__.pre_save is Field.pre_save):
                    update_fields.update({field.name, field.attname})
            row.save(using=queryset.db, update_fields=update_fields)
        else:
            row.save(using=queryset.db)
    return row, False


class _NumberTaken:
    """
    A number taken inside a transaction the caller opened, marked on the object (O593): what it held before,
    the number taken, and whether the method made the row (pk, adding). Whether that transaction kept it is
    asked of the row itself when it next matters (_give_back_a_rolled_back_number).
    """

    def __init__(self, held, number, pk, adding):
        self.held, self.number, self.pk, self.adding = held, number, pk, adding


def _give_back_a_rolled_back_number(instance):
    """
    Before a method that numbers decides on `instance.number`: a number it took inside a caller's transaction
    is kept while its row holds it (committed, or that transaction still open), and given back once the row
    does not (that transaction, or a savepoint in it, rolled back, and the sequence with it); with it the row
    the method made, if it made one (pk and adding), so the next save numbers and inserts afresh instead of
    updating a row that is not there. Read off the row, not off Django's on-commit bookkeeping: a callback
    raising before the mark's would have read a commit as a rollback.
    """
    taken = instance.__dict__.get("_number_taken")
    if taken is None:
        return
    if instance.number != taken.number:
        del instance.__dict__["_number_taken"]  # read again from the database, or set, since
        return
    # A row the method made is known by when it was made as well: SQLite gives a rolled-back id to the next
    # row, and the next stoppage, numbered from the same rolled-back sequence, had this one's id and number.
    model = type(instance)
    fields = ["number"]
    if taken.pk is None and any(field.name == "created_at" for field in model._meta.concrete_fields):
        fields.append("created_at")
    stored = (model._base_manager.filter(pk=instance.pk).values_list(*fields).first()
              if instance.pk is not None else None)
    if stored == tuple(getattr(instance, name) for name in fields):
        return
    del instance.__dict__["_number_taken"]
    instance.number = taken.held
    if taken.pk is None:
        instance.pk = None
        instance._state.adding = taken.adding


@contextlib.contextmanager
def gives_back_its_number(instance):
    """
    A number taken inside the block and rolled back with it is given back on the object in hand too (O257).

    The sequence rolls back with the posting that failed, so the next document takes that number; the object
    still carrying it, retried, saved a second document under a number another had taken since (a refused
    UNIQUE number). What it held before the block is put back, so a retry takes a fresh one.

    The same when the block returns and a transaction the caller opened around it rolls back afterwards
    (O593: `with atomic(): invoice.post(); <fails>`): the number is marked as taken in that transaction, and
    the next method on the object that numbers (every @serialised one, every @numbered_in_one_transaction
    save) gives it back first. Without that the invoice, posted again, skipped numbering (only its state
    fields are read again) and was refused on the number the next invoice had taken since.
    """
    numbered = any(field.name == "number" for field in type(instance)._meta.concrete_fields)
    if numbered:
        _give_back_a_rolled_back_number(instance)
    held = instance.number if numbered else None
    pk, adding = instance.pk, instance._state.adding
    try:
        yield
    except BaseException:
        if numbered:
            instance.number = held
        raise
    if numbered and instance.number != held and in_a_transaction_it_opened():
        instance.__dict__["_number_taken"] = _NumberTaken(held, instance.number, pk, adding)


def numbered_in_one_transaction(method):
    """
    A save() that takes a document number takes it and saves in one transaction it opens (O257): a number
    taken in a transaction of its own, then a save refused, was a gap in the series. Rolled back, the
    number is given back on the object too (gives_back_its_number).
    """
    import functools

    @functools.wraps(method)
    def inner(self, *args, **kwargs):
        with gives_back_its_number(self):
            with transaction.atomic():
                return method(self, *args, **kwargs)
    return inner


def month_end(day):
    """
    The last day of the month `day` falls in. One rule: hr's calendars and planning's history each wrote their own
    (the redundant-code audit of 16 November, M11), the one in imports never called.
    """
    if day.month == 12:
        return datetime.date(day.year, 12, 31)
    return datetime.date(day.year, day.month + 1, 1) - datetime.timedelta(days=1)


def to_date(value):
    """
    Normalise a date-ish value. Django allows assigning an ISO string to a
    DateField, so a model attribute can still be a string before any
    refresh — which breaks date arithmetic in posting logic.
    """
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        # The day it was at the plant, not in Greenwich: 01:00 in Kolkata
        # is still the previous day in UTC.
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    if isinstance(value, datetime.date):
        return value
    text = str(value).strip()
    if not text:
        # What a form sends for a date box left empty: not given.
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        # Refused in words, not a server error: forty-two API actions read
        # a date through here, and a mistyped one was a 500 on each.
        raise ValidationError(f"{value!r} is not a date. Write it as 2026-03-31.") from None


def day_that_has_come(day, refused):
    """
    `day`, refused when it is still to come at the plant.

    What is posted for a day has happened on it: depreciation charged
    through June of next year, or a void dated next week, has the books
    saying now what is not yet so. `refused` is the refusal up to the day,
    "FA-2026-00001 is not depreciated through".
    """
    day = to_date(day)
    if day > timezone.localdate():
        raise ValidationError(f"{refused} {day}: that day has not come.")
    return day


# -- Taking something back -----------------------------------------------------

# Set while a step that takes something back runs (O354): a void, a reversal, a cancellation, a
# return either way, a credit or debit note. A switched-off account or cost centre refuses new
# postings and nothing a correction posts, since a correction is always possible (O283, decided). An
# explicit marker each correction step carries, never a name read off the stack: a new posting made
# under a function called reverse_something is new business.
_TAKING_BACK = contextvars.ContextVar("taking_back", default=False)


@contextlib.contextmanager
def taking_back():
    """Everything posted inside takes something back."""
    token = _TAKING_BACK.set(True)
    try:
        yield
    finally:
        _TAKING_BACK.reset(token)


def is_taking_back():
    return _TAKING_BACK.get()


def takes_back(method=None, *, when=None):
    """
    Mark a correction step: what it posts takes something back. `when(self)` for a method that is a
    correction only sometimes (a delivery's post() when the delivery is a return).
    """
    import functools

    def wrap(method):
        @functools.wraps(method)
        def inner(*args, **kwargs):
            if when is not None and not when(args[0]):
                return method(*args, **kwargs)
            with taking_back():
                return method(*args, **kwargs)
        inner.takes_back = True
        return inner
    return wrap(method) if method is not None else wrap


# A government portal stamps its answer by its own clock, which may run ahead of the plant's (decided:
# five minutes, no more).
PORTAL_CLOCK_AHEAD = datetime.timedelta(minutes=5)


def moment_that_has_come(moment, refused):
    """
    `moment`, refused when it is still to come: what a government portal answers with (the e-invoice
    acknowledgement, an e-way bill's generation, a cancellation) is when it acted, and an answer from
    next week is no answer. A future acknowledgement made the IRN uncancellable until then, and a
    future e-way bill cancellable "within 24 hours" for good (O289).

    The portal stamps the time by its own clock, so up to five minutes ahead of the plant's
    (PORTAL_CLOCK_AHEAD) is taken as clock skew; 4:59 ahead is taken and 5:01 refused. Use it only for a
    time such a portal stamps. `refused` ends the refusal, "the portal answers with when it acted".
    """
    if moment > timezone.now() + PORTAL_CLOCK_AHEAD:
        raise ValidationError(f"{timezone.localtime(moment):%d %b %Y %H:%M} has not come; {refused}.")
    return moment


def correction_date(on_date, original, refused, since):
    """
    The day a correction is dated: `on_date`, or the plant's today.

    Never before `original`, the day of what it takes back: a lathe bought
    on 1 January and disposed of on 15 December before it left the plant
    account at -12,000 over the year end, with nothing yet to take off.
    Never a day still to come either (day_that_has_come), with one
    exception: `original` itself, when it is still to come. A run posted on
    8 October for a pay date of the 11th could be voided neither on the 8th,
    before it was paid, nor on the 11th, which had not come, and stood
    unvoidable until then. Dated on `original`, the correction cancels the
    entry on the very day it stands, so the books never say more than they
    did; that day is also its default. Any later day still to come is
    refused as before.

    `refused` begins the refusal, "FA-2026-00001 is not disposed of on";
    `since` says what happened on `original`, "it was acquired".
    """
    original = to_date(original)
    today = timezone.localdate()
    latest = today if original is None else max(today, original)
    day = to_date(on_date) or latest
    if original is not None and day < original:
        raise ValidationError(f"{refused} {day}: {since} on {original}.")
    if day > latest:
        raise ValidationError(f"{refused} {day}: that day has not come.")
    return day


# -- Shared rule A: frozen once it moved -------------------------------------

# What freezes a field: confirming the order (its party, its currency, the
# order a line is on: what confirm() asked, which an edit would undo
# unasked), anything shipped, received, invoiced or billed against the
# record, or only an invoice or bill (a price may still be agreed again
# after the goods came, never after they were billed).
CONFIRMED, MOVED, BILLED = "confirmed", "moved", "billed"


def refuse_changing_what_moved(instance, hold):
    """
    Shared rule A: the fields a record declares frozen once it moved stay
    as they were once anything has moved against it.

    A shipped line's item was changed to another, and the return of the
    five widgets that had gone put five gadgets on the shelf; a shipped
    order was moved to another customer, in another currency, and the rest
    was billed to them; the purchase side the same. Confirming and shipping
    had asked about the customer, the currency and the item; an edit asked
    nothing.

    So did a confirmed order moved to another customer, with none of what
    confirming asks asked: their exposure stood at 1,100 against a limit of
    500. Anything moved after confirmation is made afresh.

    The model declares FROZEN_ONCE_MOVED, {field: CONFIRMED, MOVED or
    BILLED}, and answers what_moved_against_it(kind): what has happened,
    as words that follow "has" ("shipped on DO-0001", "been confirmed"),
    or nothing. `hold` takes the locks
    the documents that move it post under, so nothing posts between the
    question and the write; it is called only when a frozen field changed.
    Asked in save(), where every edit passes, the API's and the code's.
    """
    frozen = type(instance).FROZEN_ONCE_MOVED
    if instance.pk is None:
        return
    fields = {name: instance._meta.get_field(name) for name in frozen}
    stored = type(instance)._base_manager.filter(pk=instance.pk).values(
        *(field.attname for field in fields.values())).first()
    if stored is None:
        return
    changed = [name for name, field in fields.items()
               if field.to_python(getattr(instance, field.attname)) != field.to_python(stored[field.attname])]
    if not changed:
        return
    hold()
    for name in changed:
        moved = instance.what_moved_against_it(frozen[name])
        if moved:
            # Named as it stands, not as the edit would have it: "Gadget x10 has shipped" of five widgets.
            as_stored = type(instance)._base_manager.get(pk=instance.pk)
            raise ValidationError({name: [
                f"{as_stored} has {moved}; its {fields[name].verbose_name} can no longer change."]})


# -- Shared rule B: a line answers to its document ---------------------------

def documents_it_answers_to(line, field):
    """
    The document `line` names now and the one it named as stored, as rows
    to hold: the one it would leave and the one it would join.
    """
    fk = line._meta.get_field(field)
    ids = {getattr(line, fk.attname)}
    if line.pk is not None:
        ids.add(type(line)._base_manager.filter(pk=line.pk).values_list(fk.attname, flat=True).first())
    return [fk.related_model(pk=pk) for pk in sorted(ids - {None})]


def _closed(document):
    """In a state its lines take no change in: its CLOSED_STATES (O442), else posted."""
    states = getattr(type(document), "CLOSED_STATES", None)
    return document.status in states if states is not None else document.posted


def answer_to_its_document(line, field, refused, fixed=None):
    """
    Shared rule B: a line is changed, added or removed only while both the
    document it leaves and the one it joins take changes.

    Asked of the one it joins alone, a Sales Rep moved the only line off a
    posted invoice into a draft: the invoice read no lines and its entry
    still said 100. Asked without the document's lock, a line was added to
    a bill as it posted: the bill showed 100.00 while payables held 50.00.
    So both are held (lock_rows) before either is read, and read again from
    the database once held, never from the object in hand.

    `fixed(document)` says whether the document takes no change to its
    lines (default: a state it names in CLOSED_STATES, else posted); `refused` is the refusal, words or
    words worked out from the document. Call it first in the line's save()
    and delete(), inside their transaction, and name the same rows in the
    line's locked_before_it() (documents_it_answers_to), so an edit through
    the API holds the document before the line, as posting does.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("answer_to_its_document() outside a transaction holds nothing.")
    held = documents_it_answers_to(line, field)
    lock_rows(*held, refresh=False)
    fixed = fixed or _closed
    model = line._meta.get_field(field).related_model
    for document in model._base_manager.filter(pk__in=[row.pk for row in held]):
        if fixed(document):
            raise ValidationError(refused(document) if callable(refused) else refused)


# -- Shared rule C: a correction stands --------------------------------------

# The fields that record a correction made, and who or what made it: a void, a cancellation, a reversal, a taking
# back, a withdrawal, and the entry, note or document it was made by. Each is written once, by the method that
# corrects, and never cleared or moved by a save (correction_stands). audit_invariants
# (corrections_outside_the_rule) reports a field named as one of these and left out.
CORRECTIONS = frozenset((
    "voided_at", "voided_on", "voided_by", "voided_entry", "void_entry", "void_note", "void_reversal_entry",
    "void_variance_entry",
    "cancelled_at", "cancelled_on", "cancelled_by", "cancellation_note",
    "reversed_entry", "reversed_on", "reversed_step", "reversal", "reversal_entry", "reversal_movement",
    "recovery_reversal", "settlement_reversal_entry",
    "taken_back_entry", "taken_back_on",
    "released_entry", "fx_released_entry",
    "withdrawn_at", "withdrawn_on", "withdrawn_by",
))

_CORRECTIONS_KEPT = {}


def corrections_kept(model):
    """
    The fields of `model` that correction_stands keeps: its fields named in
    CORRECTIONS, but any it takes back on purpose by a method of its own,
    which the model names with why in CORRECTIONS_TAKEN_BACK ({field: words}).
    """
    try:
        return _CORRECTIONS_KEPT[model]
    except KeyError:
        taken_back = getattr(model, "CORRECTIONS_TAKEN_BACK", {})
        kept = tuple(field for field in model._meta.concrete_fields
                     if field.name in CORRECTIONS and field.name not in taken_back)
        _CORRECTIONS_KEPT[model] = kept
        return kept


def correction_stands(sender, instance, raw=False, update_fields=None, **kwargs):
    """
    Shared rule C: a correction stands. Once a record is voided, cancelled,
    reversed or taken back, no save clears what says so, nor moves it onto
    another entry or day: what corrected it (a reversal posted, a debit note,
    drafts deleted, deliveries freed) stays in the books, and the record
    stood up again beside it counts twice, or for nothing. A voided TDS
    challan saved with no void read as paid while its reversal stood and the
    bank showed nothing paid (O635). A cancelled price-variation bill stood
    again with no invoice, its deliveries reading as billed, so the variation
    was never invoiced (O637); so could a cancelled self-invoice or payment
    voucher, a reversed customer TDS, a voided restatement, bill of entry or
    station figure. Each model guarded its own, each a different part, and
    some none, or with a guard any save naming update_fields went past.

    A pre_save receiver (apps.core.apps), so every save is asked: the model's
    own, a super().save() past its guard, and one naming update_fields, of
    the fields it names. Not a migration's model, nor a raw load. A model
    that takes a correction back by a method of its own names the field in
    CORRECTIONS_TAKEN_BACK. QuerySet.update() is not asked: Django sends no
    signal for it.
    """
    if raw or instance._state.adding or not sender.__module__.startswith("apps."):
        return
    fields = corrections_kept(sender)
    if update_fields is not None:
        fields = tuple(field for field in fields if field.name in update_fields or field.attname in update_fields)
    if not fields:
        return
    stored = sender._base_manager.filter(pk=instance.pk).values(*(field.attname for field in fields)).first()
    if stored is None:
        return
    for field in fields:
        was = stored[field.attname]
        if was is not None and field.to_python(getattr(instance, field.attname)) != was:
            as_stored = sender._base_manager.get(pk=instance.pk)
            raise ValidationError(
                f"{as_stored}'s {field.verbose_name} is recorded, and a correction stands: it is not undone or "
                "moved, since what it did stays in the books. Enter the record again as a new one.")


# -- Shared rule D: a record is kept as it was made ---------------------------

# What a refusal says a wrong one is, where the model names nothing of its own (CORRECTED_BY).
CORRECTED_BY = "taken back by its correction and entered again"


def _in_words(record):
    """`record` in words: its own str(), or, where its model words none, its kind and number (tape count 7)."""
    if any("__str__" in cls.__dict__ for cls in type(record).__mro__ if cls.__module__.startswith("apps.")):
        return str(record)
    return f"{record._meta.verbose_name.capitalize()} {record.pk}"


def _empty(field, value):
    """Whether `value` is what `field` holds before anything is written to it: nothing, or its default."""
    if value is None or value == "":
        return True
    return field.has_default() and not callable(field.default) and value == field.to_python(field.default)


def kept_as_made(sender, instance, raw=False, update_fields=None, **kwargs):
    """
    Shared rule D: a record that names what its own methods write after it
    is made keeps every other field as it was made (O639). A figure
    weighed, a deduction booked, a restatement made: each is a fact the
    shelf or the books took when it happened. Changed by a save after it, a
    doff's net weight read another figure than the lot it put on the shelf,
    a customer's TDS another amount or day than the entry it booked, and a
    restatement another gain account than the one its entry credited. Each
    kept only how it is made, or nothing.

    WRITTEN_AFTER names the fields its own methods write after (a mount
    finished, a clock stopped, a void), each written once, from empty (its
    default or nothing): a restatement's entry, once made, is not re-pointed
    at another. WRITTEN_AGAIN names, with why, the ones written more than
    once ({field: words}): a deduction confirmed and unconfirmed. updated_at
    and updated_by go with any write. CORRECTED_BY words what a wrong one
    is instead (default: taken back by its correction and entered again).

    A pre_save receiver (apps.core.apps), after correction_stands, so a
    super().save() past a model's own guard is asked too, and a save naming
    update_fields of the fields it names. A save that changes nothing
    passes. QuerySet.update() is not asked: Django sends no signal for it.
    Its delete is refused, before Django's collector for its own or a
    QuerySet's (apps.core.apps.kept_before_a_delete), and in pre_delete for
    a cascade (kept_as_made_deleted). audit_invariants
    (corrections_kept_by_nothing) reports a model with a correction and
    neither this nor a save() of its own.
    """
    written_after = getattr(sender, "WRITTEN_AFTER", None)
    if raw or written_after is None or instance._state.adding:
        return
    again = getattr(sender, "WRITTEN_AGAIN", {})
    fields = [field for field in sender._meta.concrete_fields
              if not field.primary_key and field.name not in again and field.name not in ("updated_at", "updated_by")]
    if update_fields is not None:
        fields = [field for field in fields if field.name in update_fields or field.attname in update_fields]
    if not fields:
        return
    stored = sender._base_manager.filter(pk=instance.pk).values(*(field.attname for field in fields)).first()
    if stored is None:
        return
    changed = [str(field.verbose_name) for field in fields
               if field.to_python(getattr(instance, field.attname)) != stored[field.attname]
               and not (field.name in written_after and _empty(field, stored[field.attname]))]
    if changed:
        as_stored = _in_words(sender._base_manager.get(pk=instance.pk))
        raise ValidationError(f"{as_stored} is kept as it was made, and this would change its {', '.join(changed)}: "
                              f"a wrong one is {getattr(sender, 'CORRECTED_BY', CORRECTED_BY)}.")


def kept_as_made_deleted(sender, instance, **kwargs):
    """Shared rule D's delete: a record kept as it was made is not deleted, but corrected (O639)."""
    if getattr(sender, "WRITTEN_AFTER", None) is not None:
        raise ValidationError(f"{_in_words(instance)} is kept as it was made: not deleted, but "
                              f"{getattr(sender, 'CORRECTED_BY', CORRECTED_BY)}.")


class Country(TimeStampedModel):
    code = models.CharField(max_length=2, unique=True, help_text="ISO 3166-1 alpha-2, e.g. US")
    name = models.CharField(max_length=128)

    class Meta:
        verbose_name_plural = "countries"
        ordering = ["name"]

    def __str__(self):
        return self.name


# What is already booked in the base currency, said by the modules that
# book it (accounting registers its posted entries from its ready()): core
# keeps the currency and imports none of them.
_BOOKED_IN_BASE = []


def register_booked_in_base(ask):
    """ask() -> words naming what is booked ("A posted journal entry"), or ""."""
    if ask not in _BOOKED_IN_BASE:
        _BOOKED_IN_BASE.append(ask)


# Whether the plant works on a day, asked of whoever keeps its calendar: hr
# registers its public holidays. Core keeps the question and imports none of
# them, so quality counts a Quality Manager's day without importing hr (O203).
_WORKING_DAY = []
WORKING_WEEKDAYS = frozenset({1, 2, 3, 4, 5})  # ISO weekdays: hr's DEFAULT_WORKING_DAYS, "12345"


_LOGIN_ENDED = []
_LOGINS_ENDED = []


def register_login_end(ask, ended):
    """
    ask(user, day) -> why that login no longer acts for anybody on `day`, or None. hr registers a
    leaver's: the login of someone whose leaving date has passed (O300). core imports no module, so
    whoever knows when a login's person has gone says so here.

    ended(day) -> a Q over auth.User: the same rule as a query, for a list that asks "which logins
    have ended" (logins_ended). Both are registered together, and hr builds both from one Q, so the
    mark a login carries and the list it is filed under cannot drift (O469).
    """
    if ask not in _LOGIN_ENDED:
        _LOGIN_ENDED.append(ask)
    if ended not in _LOGINS_ENDED:
        _LOGINS_ENDED.append(ended)


def logins_ended(day=None):
    """A Q over auth.User: the logins login_ended answers for on `day` (the plant's today when not given)."""
    day = to_date(day) if day is not None else timezone.localdate()
    query = Q(pk__in=[])
    for ended in _LOGINS_ENDED:
        query |= ended(day)
    return query


def login_ended(user, day=None, cached=False):
    """
    Why `user` may neither sign in nor decide on `day` (the plant's today when not given), or None.

    Asked at sign-in and on every request after it (core.auth's backend), by an integration's key, and
    by every approval: a login stays the person's only while they work here.
    """
    if user is None or getattr(user, "pk", None) is None:
        return None
    day = to_date(day) if day is not None else timezone.localdate()
    # `cached`: the backend's question, asked on every request of a session, is answered once per
    # request (held with the request's company, never across requests). A decision asks afresh.
    held = _COMPANY.get() if cached else None
    key = ("login_ended", user.pk, day)
    if held is not None and key in held:
        return held[key]
    said = next((said for said in (ask(user, day) for ask in _LOGIN_ENDED) if said), None)
    if held is not None:
        held[key] = said
    return said


def check_login_acts(by, day=None):
    """
    Refuse a decision by a login whose person has left (login_ended), in their words. The one rule
    every login-keyed approval asks: orders (ApprovableMixin), requisitions, recipe changes and
    quality decisions (O300); hr's decisions by an Employee ask hr.check_still_working.
    """
    said = login_ended(by, day)
    if said:
        raise ValidationError(said)


def register_working_day(ask):
    """
    ask(day) -> False for a day the plant does not work (a holiday), True for one its own
    calendar says it works (a Saturday shift), None to leave it to the week. A False wins.
    """
    if ask not in _WORKING_DAY:
        _WORKING_DAY.append(ask)


def is_working_day(day, weekdays=WORKING_WEEKDAYS):
    """
    Whether `day` is worked: as the registered calendars say (any False shuts it; a True opens it,
    as the plant's own week does for a Saturday), else a weekday of `weekdays`.
    """
    answers = [ask(day) for ask in _WORKING_DAY]
    if any(answer is False for answer in answers):
        return False
    if any(answer is True for answer in answers):
        return True
    return day.isoweekday() in weekdays


def next_working_day(day, weekdays=WORKING_WEEKDAYS):
    """The first working day after `day`: Diwali, a Saturday or a Sunday is not one."""
    day += datetime.timedelta(days=1)
    for _ in range(366):
        if is_working_day(day, weekdays):
            return day
        day += datetime.timedelta(days=1)
    raise ValidationError(f"No working day in the year after {day}: the calendar keeps none.")


# What the modules that read the company's settings refuse of them
# (accounting, the bank a payment goes through), asked as it is saved;
# core imports none of them.
_COMPANY_CHECKS = []


def register_company_check(check):
    """check(company) raises ValidationError for a setting its module cannot work with."""
    if check not in _COMPANY_CHECKS:
        _COMPANY_CHECKS.append(check)


class Currency(AuditModel):
    code = models.CharField(max_length=3, unique=True, help_text="ISO 4217 code, e.g. USD")
    name = models.CharField(max_length=64)
    symbol = models.CharField(max_length=8, blank=True)
    decimal_places = models.PositiveSmallIntegerField(default=2)
    is_base = models.BooleanField(
        default=False,
        help_text="The company's single reporting/functional currency. At most one Currency may set this.",
    )

    class Meta:
        verbose_name_plural = "currencies"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_base"],
                condition=Q(is_base=True),
                name="unique_base_currency",
            )
        ]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        was_base = (Currency.objects.filter(pk=self.pk).values_list("is_base", flat=True).first()
                    if self.pk else False)
        if bool(was_base) != self.is_base:
            if was_base and Company.objects.filter(base_currency=self).exists():
                raise ValidationError(
                    f"The company keeps its books in {self.code}. Point the company at another "
                    "base currency first."
                )
            booked = next((said for said in (ask() for ask in _BOOKED_IN_BASE) if said), "")
            if booked:
                raise ValidationError(
                    f"{booked} is already booked in the base currency; moving it would restate "
                    "every posted amount."
                )
        super().save(*args, **kwargs)

    def rate_on(self, on_date=None):
        """
        Units of the base currency that one unit of this currency buys on
        `on_date`, using the most recent rate effective on or before it.
        The base currency is always 1.
        """
        if self.is_base:
            return Decimal("1")
        on_date = on_date or timezone.localdate()
        rate = self.rates.filter(valid_from__lte=on_date).order_by("-valid_from").first()
        if rate is None:
            raise ValidationError(f"No exchange rate for {self.code} effective on {on_date}.")
        return rate.rate

    def to_base(self, amount, on_date=None):
        return amount * self.rate_on(on_date)

    def from_base(self, amount, on_date=None):
        return amount / self.rate_on(on_date)

    def convert_to(self, amount, target_currency, on_date=None):
        if self == target_currency:
            return amount
        return target_currency.from_base(self.to_base(amount, on_date), on_date)


class ExchangeRate(AuditModel):
    """
    Date-effective rate, quoted against the base currency. A rate applies
    from `valid_from` until superseded by a later one, so historical
    transactions keep converting at the rate that applied on their date.
    """

    currency = models.ForeignKey(Currency, on_delete=models.CASCADE, related_name="rates")
    rate = models.DecimalField(
        max_digits=18,
        decimal_places=8,
        help_text="Units of the base currency per 1 unit of this currency.",
    )
    valid_from = models.DateField()

    class Meta:
        ordering = ["currency", "-valid_from"]
        constraints = [
            models.UniqueConstraint(
                fields=["currency", "valid_from"], name="unique_rate_per_currency_date"
            ),
            models.CheckConstraint(check=Q(rate__gt=0), name="exchange_rate_positive"),
        ]

    def __str__(self):
        return f"1 {self.currency} = {self.rate} (base) from {self.valid_from}"

    def clean(self):
        self._check_rate()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_rate()
        super().save(*args, **kwargs)

    def _check_rate(self):
        if self.currency_id and self.currency.is_base and self.rate != Decimal("1"):
            raise ValidationError("The base currency's rate against itself must be 1.")


class UnitOfMeasureCategory(models.TextChoices):
    COUNT = "count", "Count"
    WEIGHT = "weight", "Weight"
    VOLUME = "volume", "Volume"
    LENGTH = "length", "Length"
    TIME = "time", "Time"
    OTHER = "other", "Other"


class UnitOfMeasure(AuditModel):
    code = models.CharField(max_length=16, unique=True, help_text="e.g. pcs, kg, L")
    name = models.CharField(max_length=64)
    category = models.CharField(
        max_length=16, choices=UnitOfMeasureCategory.choices, default=UnitOfMeasureCategory.COUNT
    )
    base_unit = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="derived_units",
        help_text="Leave blank if this unit IS a base unit (e.g. 'each', 'kg').",
    )
    conversion_factor = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("1"),
        help_text="Quantity in this unit * conversion_factor = equivalent quantity in base_unit.",
    )

    class Meta:
        ordering = ["code"]
        constraints = [
            # A zero or negative factor makes every conversion through this
            # unit either a division by zero or a sign flip, and there is no
            # sensible reading of "one case is zero eaches".
            models.CheckConstraint(
                check=Q(conversion_factor__gt=0), name="uom_conversion_factor_positive"
            ),
        ]

    def __str__(self):
        return self.code

    def clean(self):
        self._check_base_unit()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_base_unit()
        super().save(*args, **kwargs)

    def _check_base_unit(self):
        if self.base_unit_id and self.base_unit_id == self.pk:
            raise ValidationError("A unit of measure cannot be its own base unit.")
        if self.base_unit_id and self.base_unit.category != self.category:
            raise ValidationError("base_unit must be in the same category as this unit.")

    def root(self):
        """
        The unit at the bottom of this one's chain — the one everything in
        its category is ultimately counted in.

        Two units are comparable exactly when they share a root, which is
        the only question anyone actually asks. Category alone is not
        enough: two unrelated weight chains are both weights and still
        have no factor between them.
        """
        unit = self
        seen = {self.pk}
        while unit.base_unit_id:
            if unit.base_unit_id in seen:
                raise ValidationError(
                    f"Unit {unit} is defined in terms of itself, so no quantity "
                    "in it can be converted."
                )
            seen.add(unit.base_unit_id)
            unit = unit.base_unit
        return unit

    def factor_to_root(self):
        """How many root units one of this unit is worth."""
        factor = Decimal("1")
        unit = self
        seen = {self.pk}
        while unit.base_unit_id:
            if unit.base_unit_id in seen:
                raise ValidationError(
                    f"Unit {unit} is defined in terms of itself, so no quantity "
                    "in it can be converted."
                )
            seen.add(unit.base_unit_id)
            factor *= unit.conversion_factor
            unit = unit.base_unit
        return factor

    def convert_to(self, quantity, target):
        """
        Restate a quantity in another unit of the same chain.

        Refuses rather than guesses when the two do not share a root. A
        widget counted in eaches cannot be ordered by the kilogram, and
        silently treating 10 kg as 10 eaches is how a stock ledger starts
        disagreeing with the shelf.
        """
        if target is None or target.pk == self.pk:
            return quantity
        mine, theirs = self.root(), target.root()
        if mine.pk != theirs.pk:
            raise ValidationError(
                f"Cannot convert {self} to {target}: they are not the same kind of "
                f"measure ({self} is counted in {mine}, {target} in {theirs})."
            )
        return quantity * self.factor_to_root() / target.factor_to_root()


class PartyTag(TimeStampedModel):
    name = models.CharField(max_length=64, unique=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Party(Extensible, AuditModel):
    """
    A single legal/physical entity the business deals with. One Party can hold
    multiple roles (customer, vendor, employee) via PartyRoleAssignment instead
    of being duplicated per module — the whole point of a shared kernel is that
    Accounting and Inventory refer to the same Party record, not their own copies.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    legal_name = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    tax_id = models.CharField(max_length=64, blank=True)
    default_currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="parties"
    )
    payment_terms = models.ForeignKey(
        "PaymentTerms", null=True, blank=True, on_delete=models.PROTECT, related_name="parties"
    )
    tags = models.ManyToManyField(PartyTag, blank=True, related_name="parties")
    is_active = models.BooleanField(default=True)
    website = models.URLField(blank=True)
    cin = models.CharField("CIN", max_length=21, blank=True,
                           help_text="Corporate identity number, for a company: U25209MH2015PTC123456.")
    iec = models.CharField("IEC", max_length=10, blank=True,
                           help_text="Importer-exporter code, for a party trading across the border.")
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="group_members",
        help_text="The group or head company it belongs to: a cement group's several plants.",
    )
    notes = models.TextField(blank=True, help_text="What the office should know that no field holds.")

    class Meta:
        verbose_name_plural = "parties"
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def save(self, *args, **kwargs):
        self.cin, self.iec = self.cin.strip().upper(), self.iec.strip().upper()
        if self.cin and not CIN_SHAPE.match(self.cin):
            raise ValidationError({"cin": [f"{self.cin} is not the shape of a CIN: L or U, five digits, the "
                                           "state's two letters, the year, three letters, six digits."]})
        if self.iec and not IEC_SHAPE.match(self.iec):
            raise ValidationError({"iec": [f"{self.iec} is not an IEC: ten letters and digits."]})
        # A group is a tree: it cannot belong to itself, or to one of its own members.
        node, seen = self.parent, set()
        while node is not None and node.pk not in seen:
            if self.pk is not None and node.pk == self.pk:
                raise ValidationError({"parent": [f"{self.name} cannot belong to itself or to one of its own members."]})
            seen.add(node.pk)
            node = node.parent
        super().save(*args, **kwargs)

    def primary_address(self, address_type=None):
        addresses = self.addresses.filter(is_active=True)
        if address_type:
            addresses = addresses.filter(address_type=address_type)
        return addresses.order_by("-is_primary").first()

    def billing_address(self):
        return self.primary_address(AddressType.BILLING)

    def shipping_address(self):
        """Falls back to the billing address, which is how most ERPs behave."""
        return self.primary_address(AddressType.SHIPPING) or self.billing_address()

    def primary_contact(self):
        return self.contacts.filter(is_active=True).order_by("-is_primary").first()


CIN_SHAPE = re.compile(r"^[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$")
IEC_SHAPE = re.compile(r"^[A-Z0-9]{10}$")


class PartyRole(models.TextChoices):
    CUSTOMER = "customer", "Customer"
    VENDOR = "vendor", "Vendor"
    EMPLOYEE = "employee", "Employee"
    OTHER = "other", "Other"


class PartyRoleAssignment(AuditModel):
    party = models.ForeignKey(Party, related_name="role_assignments", on_delete=models.CASCADE)
    role = models.CharField(max_length=16, choices=PartyRole.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["party", "role"], name="unique_party_role")
        ]

    def __str__(self):
        return f"{self.party} [{self.role}]"



def require_role(party, role):
    """
    `party`, where one is named, holds `role` (PartyRole); refused in words where it does not. One rule for every
    record that names a customer, a vendor or an employee: sales, purchasing and hr each kept their own copy, the
    employee's word for word three times (the redundant-code audit of 16 November, M1).
    """
    if party and not party.role_assignments.filter(role=role).exists():
        raise ValidationError(f"{party} does not have the {PartyRole(role).label} role.")


def names_another(row, field):
    """New, or `field` now names another party than the one stored: when a role is first known to matter (M2)."""
    if row._state.adding or row.pk is None:
        return True
    return not type(row)._base_manager.filter(pk=row.pk, **{f"{field}_id": getattr(row, f"{field}_id")}).exists()

def only_one(row, field, **scope):
    """
    Setting a yes-or-no that only one row may hold clears it on the
    others in the same scope: the primary address, the policy in force.

    Ticking it on the new row means the old one no longer holds it, and
    nobody should have to untick that first; leaving two holding it
    makes whichever reads "the" one pick by the order rows come in.
    Called from save() inside the save's own transaction, so a refused
    save clears nothing.
    """
    if not getattr(row, field):
        return
    type(row)._base_manager.filter(**{field: True}, **scope).exclude(pk=row.pk).update(
        **{field: False}, updated_at=timezone.now(), updated_by_id=row.updated_by_id)


def take_primary(row, **scope):
    """
    One primary per party (and kind of address). A scope with no party is
    no scope: the company's own address is nobody's rival, and the
    database does not hold party-less rows to one.
    """
    if None in scope.values():
        return
    if getattr(row, "is_primary", False):
        # The party first, as the row's locked_before_it() names it: two of one party's addresses
        # made primary at once each cleared nothing and both saved primary, and the second was
        # refused by the unique index (review F9). Held, the second clears the first.
        lock_rows(Party(pk=scope["party_id"]), refresh=False)
    only_one(row, "is_primary", **scope)


class AddressType(models.TextChoices):
    BILLING = "billing", "Billing"
    SHIPPING = "shipping", "Shipping"
    OFFICE = "office", "Office"
    OTHER = "other", "Other"


class Address(AuditModel):
    """
    Structured address. Kept in the kernel rather than as free text on each
    model so Sales can bill one address and ship to another, and so
    Purchasing and HR reuse the same shape.
    """

    party = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.CASCADE, related_name="addresses"
    )
    address_type = models.CharField(
        max_length=16, choices=AddressType.choices, default=AddressType.BILLING
    )
    label = models.CharField(max_length=64, blank=True)
    line1 = models.CharField(max_length=255)
    line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=128, blank=True, help_text="State, province or region.")
    postal_code = models.CharField(max_length=32, blank=True)
    country = models.ForeignKey(
        Country, null=True, blank=True, on_delete=models.PROTECT, related_name="addresses"
    )
    is_primary = models.BooleanField(default=False)
    # Made primary, it takes the flag from the others (take_primary): asked by save(), not refused before it.
    TAKES_OVER = ("is_primary",)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "addresses"
        ordering = ["party", "address_type", "-is_primary"]
        constraints = [
            models.UniqueConstraint(
                fields=["party", "address_type"],
                condition=Q(is_primary=True),
                name="one_primary_address_per_party_and_type",
            )
        ]

    # What a document prints of an address. Its label, whether it is the
    # primary one and whether it is still in use print nowhere.
    PRINTED = ("party_id", "address_type", "line1", "line2", "city", "state", "postal_code",
               "country_id")

    def __str__(self):
        return self.one_line()

    def locked_before_it(self):
        """The party (or the two, moved), as save() holds it before clearing its other primaries (take_primary)."""
        return documents_it_answers_to(self, "party")

    def save(self, *args, **kwargs):
        if self.pk:
            before = Address.objects.filter(pk=self.pk).values(*self.PRINTED).first()
            if before and any(before[name] != getattr(self, name) for name in self.PRINTED):
                printed_on = self.posted_documents()
                if printed_on:
                    raise ValidationError(
                        f"A posted {printed_on} prints this address, and every reprint would print "
                        "the new one. Add the new address and archive this one."
                    )
        with transaction.atomic():
            take_primary(self, party_id=self.party_id, address_type=self.address_type)
            super().save(*args, **kwargs)

    def posted_documents(self):
        """
        The kind of posted document that names this address, or "".

        Asked of whatever points at an address and can be posted, without
        importing it: core imports no module built on it.
        """
        for relation in self._meta.get_fields(include_hidden=True):
            if not (relation.one_to_many and relation.auto_created):
                continue
            model = relation.related_model
            if not any(field.name == "posted" for field in model._meta.get_fields()):
                continue
            if model._base_manager.filter(**{relation.field.name: self, "posted": True}).exists():
                return str(model._meta.verbose_name)
        return ""

    def one_line(self):
        parts = [self.line1, self.line2, self.city, self.state, self.postal_code]
        if self.country_id:
            parts.append(self.country.name)
        return ", ".join(part for part in parts if part)

    def formatted(self):
        lines = [self.line1]
        if self.line2:
            lines.append(self.line2)
        city_line = " ".join(part for part in [self.city, self.state, self.postal_code] if part)
        if city_line:
            lines.append(city_line)
        if self.country_id:
            lines.append(self.country.name)
        return "\n".join(lines)


class Contact(AuditModel):
    """A person at a Party. The Party is the organisation; this is who you call."""

    party = models.ForeignKey(Party, on_delete=models.CASCADE, related_name="contacts")
    first_name = models.CharField(max_length=128)
    last_name = models.CharField(max_length=128, blank=True)
    job_title = models.CharField(max_length=128, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    mobile = models.CharField(max_length=32, blank=True)
    is_primary = models.BooleanField(default=False)
    # Made primary, it takes the flag from the others (take_primary): asked by save(), not refused before it.
    TAKES_OVER = ("is_primary",)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["party", "-is_primary", "last_name", "first_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["party"],
                condition=Q(is_primary=True),
                name="one_primary_contact_per_party",
            )
        ]

    def __str__(self):
        return f"{self.full_name()} ({self.party.name})"

    def locked_before_it(self):
        """The party (or the two, moved), as save() holds it before clearing its other primaries (take_primary)."""
        return documents_it_answers_to(self, "party")

    def save(self, *args, **kwargs):
        with transaction.atomic():
            take_primary(self, party_id=self.party_id)
            super().save(*args, **kwargs)

    def full_name(self):
        return " ".join(part for part in [self.first_name, self.last_name] if part)


class ConfirmedBySomeoneElse(models.Model):
    """
    Where money goes, and a second person's word that it goes to the right one (the review panel): whoever entered
    or changed it cannot give that word, any change to where the money would go takes it away again (save), and
    whatever pays it refuses it without. One rule for a party's bank account (g98) and an employee's (g101), so the
    hole one of them had is closed in both, as the approval hole was not (mistake 5).

    A model using it names WHERE_MONEY_GOES (its fields) and CONFIRM_RIGHT, calls moved_elsewhere() from save(), and
    names in locked_before_it() what its save() holds first: confirm() holds those before the row, as save() would.
    """

    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    confirmed_at = models.DateTimeField(null=True, blank=True, editable=False)

    WHERE_MONEY_GOES = ()
    CONFIRM_RIGHT = ""

    class Meta:
        abstract = True

    def moved_elsewhere(self, kwargs):
        """
        From save(), in its transaction: where the stored row sends money and where this one would differ, so the
        confirmation goes; `kwargs` are save()'s, an update_fields among them widened to write that.
        """
        if self.pk is None:
            return
        names = [self._meta.get_field(name).attname for name in self.WHERE_MONEY_GOES]
        stored = type(self)._base_manager.filter(pk=self.pk).values(*names).first()
        if stored is not None and any(stored[name] != getattr(self, name) for name in names):
            # One person changed where the money goes: it waits for a second person again.
            self.confirmed_by, self.confirmed_at = None, None
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = list({*kwargs["update_fields"], "confirmed_by", "confirmed_at"})

    def confirm(self, by):
        """
        A second person's word that the money goes where it should: never the word of who entered or changed it.

        What save() holds first (locked_before_it: a vendor's account its party, made primary; pay details the
        employee) is held before the row. Holding the row first, confirming a primary account then took its party
        behind it, against the lock order, and the API answered 500.
        """
        return serialised(*self.WHERE_MONEY_GOES, "confirmed_at", held_first=True)(
            ConfirmedBySomeoneElse._confirmed)(self, by)

    def _confirmed(self, by):
        from .approvals import authors, check_not_raised_by

        if by is None or not by.has_perm(self.CONFIRM_RIGHT):
            raise ValidationError(f"Confirming {self._meta.verbose_name_plural} is for someone who may.")
        if self.confirmed_at is not None:
            raise ValidationError(f"{self.where_it_goes()} is confirmed already, by "
                                  f"{self.confirmed_by.get_username() if self.confirmed_by_id else 'nobody named'}.")
        check_not_raised_by(by, authors(self), self)
        self.confirmed_by, self.confirmed_at = by, timezone.now()
        self.save(update_fields=["confirmed_by", "confirmed_at", "updated_at"])
        return self

    def where_it_goes(self):
        return str(self)


class PartyBankAccount(ConfirmedBySomeoneElse, AuditModel):
    party = models.ForeignKey(Party, on_delete=models.CASCADE, related_name="bank_accounts")
    account_name = models.CharField(max_length=255)
    bank_name = models.CharField(max_length=255, blank=True)
    account_number = models.CharField(max_length=64, blank=True)
    iban = models.CharField(max_length=34, blank=True)
    swift_bic = models.CharField(max_length=11, blank=True)
    ifsc = models.CharField(max_length=11, blank=True, help_text="The branch's IFSC, for NEFT and RTGS: HDFC0001234.")
    currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    is_primary = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    # Where the money goes: a change to any of these is a new account, to be confirmed again (ConfirmedBySomeoneElse);
    # a payment refuses an account not confirmed.
    WHERE_MONEY_GOES = ("party", "account_name", "bank_name", "account_number", "iban", "swift_bic", "ifsc", "currency")
    CONFIRM_RIGHT = "core.confirm_partybankaccount"

    class Meta:
        ordering = ["party", "-is_primary"]
        constraints = [
            models.UniqueConstraint(
                fields=["party"],
                condition=Q(is_primary=True),
                name="one_primary_bank_account_per_party",
            )
        ]
        permissions = [("confirm_partybankaccount",
                        "Can confirm a party's bank account that somebody else entered or changed")]

    # Made primary, it takes the flag from the others (take_primary): asked by save(), not refused before it.
    TAKES_OVER = ("is_primary",)

    def locked_before_it(self):
        """
        The party (or the two, moved), as save() holds it before clearing its other primaries (take_primary), as an
        address's and a contact's do (g102b): without it the API held the account it edits and then cleared the
        party's other primary, a lower key of the same table, and the lock order was broken.
        """
        return documents_it_answers_to(self, "party")

    def __str__(self):
        return f"{self.account_name} ({self.party.name})"

    def clean(self):
        self._check_number()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_number()
        with transaction.atomic():
            self.moved_elsewhere(kwargs)
            take_primary(self, party_id=self.party_id)
            super().save(*args, **kwargs)

    def where_it_goes(self):
        return self.particulars()

    def _check_number(self):
        if not self.account_number and not self.iban:
            raise ValidationError("Provide either an account number or an IBAN.")
        self.ifsc = check_ifsc(self.ifsc)

    def particulars(self):
        """The account as a remittance names it: bank, number, IFSC."""
        parts = [self.bank_name, f"A/c {self.account_number}" if self.account_number else f"IBAN {self.iban}"]
        if self.ifsc:
            parts.append(f"IFSC {self.ifsc}")
        if self.swift_bic:
            parts.append(f"SWIFT {self.swift_bic}")
        return ", ".join(part for part in parts if part)


IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def check_ifsc(value):
    """An IFSC as the RBI shapes it: four letters, a zero, six characters; blank stays blank."""
    value = (value or "").strip().upper()
    if value and not IFSC.match(value):
        raise ValidationError({"ifsc": ["An IFSC is four letters, a zero and six characters: HDFC0001234."]})
    return value


class PaymentTerms(AuditModel):
    """
    When payment is due, and any early-settlement discount. Shared by
    Sales (customer invoices) and Purchasing (vendor bills) because the
    arithmetic is identical on both sides.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    net_days = models.PositiveSmallIntegerField(
        default=30, help_text="Days from document date until the full amount is due."
    )
    discount_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0"),
        help_text="Early-settlement discount, e.g. 2.00 for the '2' in 2/10 net 30.",
    )
    discount_days = models.PositiveSmallIntegerField(
        default=0, help_text="Days within which the discount applies, e.g. the '10' in 2/10 net 30."
    )
    discount_reduces_gst = models.BooleanField(
        default=False,
        help_text="The discount was agreed before the supply and reduces its value, GST included "
                  "(CGST section 15(3)(b)): given as a credit note. Off, it is a financial discount "
                  "and GST is unchanged. The accountant's choice.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "payment terms"
        ordering = ["code"]

    def __str__(self):
        return self.name

    def clean(self):
        self._check_discount()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_discount()
        super().save(*args, **kwargs)

    def _check_discount(self):
        if self.discount_percent and not self.discount_days:
            raise ValidationError("A discount percentage needs a discount window in days.")
        if self.discount_days and self.discount_days > self.net_days:
            raise ValidationError("The discount window cannot be longer than the net term.")

    def check_percentages(self):
        """
        Installment percentages must come to exactly 100.

        Checked when the term is *used*, not as each line is saved: a term
        is built one line at a time and the first line of a 50/50 would
        fail a per-line check every time. The moment a wrong answer could
        do damage is when a schedule is produced from it.
        """
        lines = list(self.lines.all())
        if not lines:
            return
        total = sum((line.percent for line in lines), Decimal("0"))
        if total != Decimal("100"):
            raise ValidationError(
                f"The installments on '{self.code}' come to {total}%, not 100%."
            )

    def schedule(self, from_date, amount):
        """
        [(due_date, amount)] for this term — the whole point of modelling
        terms as lines rather than a single number.

        "50% on order, 50% on delivery" and "30/60/90" are ordinary B2B
        terms and could not be expressed at all when a term was one
        net_days. A term with no lines is the one-installment case, which
        keeps every simple term working unchanged.
        """
        amount = Decimal(amount)
        lines = list(self.lines.all())
        if not lines:
            return [(self.due_date(from_date), amount)]

        self.check_percentages()
        rows, allocated = [], Decimal("0")
        for index, line in enumerate(lines):
            is_last = index == len(lines) - 1
            share = (
                amount - allocated if is_last
                else (amount * line.percent / Decimal("100")).quantize(Decimal("0.01"))
            )
            allocated += share
            rows.append((line.due_date(from_date), share))
        return rows

    def due_date(self, from_date):
        """The last day any of this term falls due."""
        lines = list(self.lines.all())
        if lines:
            return max(line.due_date(from_date) for line in lines)
        return from_date + datetime.timedelta(days=self.net_days)

    def discount_due_date(self, from_date):
        if not self.discount_days:
            return None
        return from_date + datetime.timedelta(days=self.discount_days)

    def discount_amount(self, amount):
        if not self.discount_percent:
            return Decimal("0")
        return (amount * self.discount_percent / Decimal("100")).quantize(Decimal("0.01"))


class PaymentTermsLine(AuditModel):
    """
    One installment of a payment term: how much, and how long after the
    document date.
    """

    terms = models.ForeignKey(PaymentTerms, on_delete=models.CASCADE, related_name="lines")
    sequence = models.PositiveSmallIntegerField(default=10)
    percent = models.DecimalField(
        max_digits=6, decimal_places=3,
        help_text="Share of the document falling due here. All lines must total 100.",
    )
    days = models.PositiveSmallIntegerField(
        default=0, help_text="Days from the document date until this installment is due."
    )
    day_of_month = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Snap to this day of the resulting month — 31 means end of month, "
                  "which is how 'net 30 EOM' is actually written.",
    )

    class Meta:
        ordering = ["sequence", "id"]
        constraints = [
            models.CheckConstraint(check=Q(percent__gt=0), name="installment_percent_positive"),
        ]

    def __str__(self):
        return f"{self.percent}% after {self.days} days"

    def due_date(self, from_date):
        due = to_date(from_date) + datetime.timedelta(days=self.days)
        if self.day_of_month:
            last = calendar.monthrange(due.year, due.month)[1]
            due = due.replace(day=min(self.day_of_month, last))
        return due


class DocumentSequence(AuditModel):
    """
    Generates human-facing document numbers (INV-2026-00001) instead of
    leaking database primary keys onto paperwork. Numbers are handed out
    under a row lock so two concurrent posts can't take the same one, and
    behind the company's numbering row (DocumentNumbering), so two posts
    numbering two types in either order never wait on each other (O257).

    Note: the lock relies on SELECT ... FOR UPDATE, which is a no-op on
    SQLite. Run PostgreSQL if concurrent numbering matters.
    """

    code = models.CharField(max_length=64, unique=True, help_text="e.g. sales.invoice")
    name = models.CharField(max_length=128)
    prefix = models.CharField(max_length=16, blank=True, help_text="e.g. INV-")
    suffix = models.CharField(max_length=16, blank=True)
    padding = models.PositiveSmallIntegerField(default=5)
    next_number = models.PositiveIntegerField(default=1)
    include_year = models.BooleanField(default=True)
    reset_yearly = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} (next: {self.peek()})"

    def save(self, *args, **kwargs):
        # Each change refused here gives a number twice, and a document
        # number is unique: the second post fails, or worse, two papers
        # carry one number. A number too high is only a gap, so raising
        # it stays allowed; there is no lowering, even before first use,
        # because nothing records whether a number was issued.
        if self.reset_yearly and not self.include_year:
            raise ValidationError({"include_year": "A sequence that starts again each year has to show "
                                                   "the year, or January's first number repeats last year's."})
        if not self._state.adding:
            before = DocumentSequence.objects.get(pk=self.pk)
            counted = self.years.exists()
            if self.code != before.code:
                raise ValidationError({"code": "The code is what the documents ask for; under a new one "
                                               "they would start a fresh sequence at 1."})
            if self.next_number < before.next_number:
                raise ValidationError({"next_number": f"Numbers up to {before.next_number - 1} may already "
                                                      "be on paper; the next one cannot go back."})
            if counted and self.next_number != before.next_number:
                raise ValidationError({"next_number": "Each year keeps its own counter now, so this number "
                                                      "is no longer read."})
            if counted and before.reset_yearly and not self.reset_yearly:
                raise ValidationError({"reset_yearly": "This sequence has counted by year; one counter from "
                                                       "here would start below numbers already issued."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A sequence is not deleted: the next document would start it again at 1.")

    def _format(self, number, year):
        middle = f"{year}-" if self.include_year else ""
        return f"{self.prefix}{middle}{str(number).zfill(self.padding)}{self.suffix}"

    @classmethod
    def next_for(cls, code, on_date=None, **defaults):
        """
        Issue the next number for `code`, creating the sequence on first use
        so posting a document never fails on missing configuration.
        """
        with transaction.atomic():
            # The numbering row before the sequence is made, too: a first number of a type inserts its
            # sequence, and another transaction making the same one waits on that insert (O257).
            DocumentNumbering.hold()
            sequence, _ = cls.objects.get_or_create(
                code=code, defaults={"name": defaults.pop("name", code), **defaults}
            )
            return sequence.next_value(on_date)

    def peek(self, on_date=None):
        """The number that would be issued next, without consuming it."""
        year = (to_date(on_date) or timezone.localdate()).year
        if not self.reset_yearly:
            return self._format(self.next_number, year)
        counter = self.years.filter(year=year).first()
        if counter is None:
            return self._format(1 if self.years.exists() else self.next_number, year)
        return self._format(counter.next_number, year)

    def next_value(self, on_date=None):
        """
        The next number for the document's own year.

        One counter per year, not one that resets whenever the year
        changes: that reset in both directions, so a late 2025 invoice
        entered after a 2026 one started 2025 again at 1, and posting
        failed on a number already used.
        """
        year = (to_date(on_date) or timezone.localdate()).year
        with transaction.atomic():
            # The company's numbering first, then this type's row (O257): a document numbering a second
            # type inside its own transaction took the second type's row after its own, and two such of
            # the other types the other way round deadlocked. Behind the one row, every transaction that
            # numbers waits for the one before it to end; a number nested in the same transaction holds it
            # already. Not a number in a transaction of its own: GST Rule 46(b) wants invoice numbers
            # consecutive, and a number taken apart from a posting that then rolled back is a gap.
            DocumentNumbering.hold()
            sequence = DocumentSequence.objects.select_for_update(no_key=True).get(pk=self.pk)
            if sequence.reset_yearly:
                # Under the sequence's lock, so two first numbers of a year
                # cannot both create the year's counter.
                # The first counter a sequence ever has starts where the
                # sequence says: numbers taken over from an older system,
                # or a sequence switched to yearly mid-year, carry on from
                # next_number. Every later year starts at 1. Once there are
                # counters, each is changed on its own (the admin's years).
                first = not sequence.years.exists()
                counter, _ = DocumentSequenceYear.objects.get_or_create(
                    sequence=sequence, year=year,
                    defaults={"next_number": sequence.next_number if first else 1},
                )
                number = counter.next_number
                counter.next_number = number + 1
                counter.save(update_fields=["next_number"])
            else:
                number = sequence.next_number
                sequence.next_number = number + 1
                super(DocumentSequence, sequence).save(update_fields=["next_number", "updated_at"])
        self.refresh_from_db()
        return self._format(number, year)


class DocumentNumbering(models.Model):
    """
    The company's one numbering row (O257), held by every transaction that takes a document number,
    before the sequence row it numbers from, until that transaction ends (DocumentSequence.next_value).

    One row for the company, which is a singleton (Company): every sequence is behind it, so two
    transactions each numbering two document types, in either order, take their sequences one after
    the other instead of each holding one and waiting for the other. A number is never taken in a
    transaction of its own: a posting that rolls back gives its number back, and the next document
    takes it, so invoice numbers stay consecutive (GST Rule 46(b)).
    """

    ROW = 1

    class Meta:
        verbose_name = "document numbering"

    def __str__(self):
        return "Document numbering"

    @classmethod
    def hold(cls):
        """Hold the numbering row until the transaction ends; inside a transaction the caller opened."""
        if not in_a_transaction_it_opened():
            raise RuntimeError("DocumentNumbering.hold() outside a transaction holds nothing.")
        from django.db import DatabaseError

        try:
            # In a savepoint: a database migrated back to before 0042 (a migration's test) has no such table,
            # and every row lock and write asks for the row; there it holds nothing, as before the table was.
            with transaction.atomic():
                row, _ = cls.objects.get_or_create(pk=cls.ROW)
        except DatabaseError as error:
            if cls._meta.db_table not in str(error):
                raise
            return None
        lock_rows(row, refresh=False)
        return row


class LoginFailure(models.Model):
    """One wrong password, kept long enough to count (apps.core.auth)."""

    # Not a business record: the company's numbering row is not taken for it (O257, apps.core.apps).
    numbering_exempt = "a wrong password counted at sign-in"
    not_edit_logged = "itself a log: one wrong password, counted"

    username = models.CharField(max_length=150, db_index=True)
    address = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.username} {self.at:%Y-%m-%d %H:%M}"


class DocumentSequenceYear(models.Model):
    """The next number of one sequence in one year."""

    sequence = models.ForeignKey(DocumentSequence, on_delete=models.CASCADE, related_name="years")
    year = models.PositiveIntegerField()
    next_number = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["sequence", "year"]
        constraints = [
            models.UniqueConstraint(fields=["sequence", "year"], name="one_counter_per_year"),
        ]

    def __str__(self):
        return f"{self.sequence.code} {self.year}: next {self.next_number}"


TAN = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")


def check_tan(value):
    """A TAN as stored: upper case, four letters, five digits and a letter; blank stays blank."""
    tan = (value or "").strip().upper()
    if tan and not TAN.match(tan):
        raise ValidationError({"tan": [f"{value!r} is not a TAN: four letters, five digits and a letter."]})
    return tan


class Company(AuditModel):
    """
    Single-company profile. Deliberately a singleton: multi-entity support
    would put a company FK on every model in the system, which is a much
    larger change and isn't built.
    """

    name = models.CharField(max_length=255)
    legal_name = models.CharField(max_length=255, blank=True)
    tax_id = models.CharField(max_length=64, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    website = models.CharField(max_length=255, blank=True)
    # Where customers pay: printed on the proforma and the invoice.
    bank_name = models.CharField(max_length=255, blank=True, help_text="The bank and branch customers pay into.")
    bank_account_number = models.CharField(max_length=64, blank=True)
    bank_ifsc = models.CharField(max_length=11, blank=True)
    # db_default too: a row written by a migration's older model, which knows no TAN, still gets "".
    # The tax deduction and collection account number: required before a TDS or TCS challan is paid or a return
    # is made, and printed on both (accounting.challans.company_tan).
    tan = models.CharField(max_length=10, blank=True, default="", db_default="", verbose_name="TAN",
                           help_text="Four letters, five digits and a letter. Required before a TDS or TCS challan "
                                     "or return is made.")
    base_currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    address = models.ForeignKey(
        Address, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    tax_rounding = models.CharField(
        max_length=16, default="line",
        choices=[("line", "Round tax per line"), ("document", "Round tax per document")],
        help_text="Some jurisdictions require tax computed on the document total per rate "
                  "rather than line by line. The two differ by pennies, which is enough to "
                  "fail a tax return's reconciliation.",
    )
    fiscal_year_start_month = models.PositiveSmallIntegerField(
        default=1, choices=[(m, datetime.date(2000, m, 1).strftime("%B")) for m in range(1, 13)]
    )
    default_inventory_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Asset account for stock value when an item doesn't name its own.",
    )
    default_cogs_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Cost of goods sold account when an item doesn't name its own.",
    )
    grni_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Goods received not invoiced: the accrual between receiving stock and "
                  "being billed for it.",
    )
    settlement_discount_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where early-settlement discounts are written off (an expense).",
    )
    bad_debt_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Expense account for receivables judged uncollectable.",
    )
    default_revenue_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where a sale is credited when its line names no revenue account.",
    )
    default_receivable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="What customers owe is booked to this, when an invoice or a receipt names "
                  "no account of its own.",
    )
    default_payable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="What is owed to vendors is booked to this, when a bill or a payment out "
                  "names no account of its own.",
    )
    default_bank_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The bank a payment goes through when it names none.",
    )
    default_purchase_expense_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where a non-stocked purchase lands when its line names no account.",
    )
    fx_gain_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Realised exchange gains — when a foreign balance settles for more base "
                  "currency than it was booked at.",
    )
    fx_loss_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Realised exchange losses — when it settles for less.",
    )
    vendor_prepayment_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Asset account holding money paid to a vendor before the goods arrive.",
    )
    settlement_discount_received_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where early-settlement discounts taken from vendors are booked "
                  "(income, or a contra-expense).",
    )
    purchase_price_variance_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where the difference lands when a vendor bills a different price than "
                  "was agreed on the order (an expense; a credit means they billed less).",
    )
    purchase_price_tolerance_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0"),
        help_text="How far above the agreed purchase price a bill may go before it is "
                  "refused. Zero means the vendor's price must match the order exactly.",
    )
    net_pay_account = models.ForeignKey(
        "accounting.Account",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="What payroll owes its staff between posting a pay run and paying "
                  "it. A control account: it is emptied by paying people, and a "
                  "balance that never clears is wages nobody has chased.",
    )
    customer_deposit_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Liability account holding money taken up front, before the goods are "
                  "delivered and the revenue is earned.",
    )
    gate_visit_open_hours = models.PositiveIntegerField(
        default=12, db_default=12, help_text="A vehicle still in the gate register after this many hours shows on the health check.")
    # Empty: a truck's weight is not asked against its load (the review panel's supply chain seat, g103).
    weighbridge_tolerance_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="How far a loaded truck's net weight may differ from the bales on it before the gate holds it. "
                  "Empty: not asked.")
    # Empty: one person posts any stock adjustment or count (the review panel's supply chain seat, g105).
    stock_adjustment_approval_above = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
        help_text="A stock adjustment or count that moves stock worth more than this, at cost, is approved by "
                  "somebody other than whoever wrote it before it posts. Empty: not asked.")
    claims_recoverable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Asset account holding what a transporter owes for goods short on the weighbridge, until "
                  "they pay or it is set off against their freight.",
    )
    # Uploaded and taken off through the company's own logo/ action (apps/core/company_logo.py), never by a PATCH:
    # a logo is kept as uploaded, and every page printed from then on carries the one named here.
    logo = models.ForeignKey("core.CompanyLogo", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                             editable=False, help_text="The logo every printed page carries.")

    class Meta:
        verbose_name_plural = "company"
        permissions = [
            ("import_records", "Can bring the old system's records in"),
            ("check_health", "Can read whether the books agree and the server is well"),
            # The managing director's morning and the margin report (apps/web/morning.py, margins.py).
            ("view_management", "Can read the plant's figures: sales, margin, cash and what is owed"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        """
        The base currency is stated twice — here and by Currency.is_base —
        and only one of them was ever read.

        Nothing consulted this field, so setting it to EUR while
        Currency.is_base said USD left the company quietly reporting in
        USD with a settings page insisting otherwise. Two sources of truth
        for one fact is a defect whichever one wins; they now have to
        agree.
        """
        self._check_base_currency()

    def _check_base_currency(self):
        if self.base_currency_id and not self.base_currency.is_base:
            raise ValidationError(
                f"{self.base_currency} is not flagged as the base currency. Set "
                "is_base on it, or point the company at the one that is."
            )

    def bank_particulars(self):
        """Where to pay, as the proforma and the invoice print it; empty until the company says."""
        if not self.bank_account_number:
            return ""
        parts = [self.bank_name, f"A/c {self.bank_account_number}"]
        if self.bank_ifsc:
            parts.append(f"IFSC {self.bank_ifsc}")
        return ", ".join(part for part in parts if part)

    def save(self, *args, **kwargs):
        self._check_base_currency()
        self.bank_ifsc = check_ifsc(self.bank_ifsc)
        self.tan = check_tan(self.tan)
        for check in _COMPANY_CHECKS:
            check(self)
        existing = Company.objects.first()
        if self._state.adding and existing is not None:
            # Stay a singleton: fold this into the existing row rather than
            # adding a second, keeping the original audit trail intact.
            self.pk = existing.pk
            self.created_at = existing.created_at
            self.created_by_id = existing.created_by_id
            kwargs.pop("force_insert", None)
        super().save(*args, **kwargs)
        held = _COMPANY.get()
        if held is not None:
            held.pop("company", None)

    @classmethod
    def get(cls):
        """
        The company, read once per request.

        Asked for per line of every document a report walks: the payment
        run asked 8,944 times for one answer. Held only for the request
        (apps.core.middleware), never across them: with several server
        processes a cache that outlived the request would keep serving a
        setting another process had already changed.
        """
        held = _COMPANY.get()
        if held is not None and "company" in held:
            return held["company"]
        company = the_one(cls, name="My Company")
        if held is not None:
            held["company"] = company
        return company

    def currency(self):
        """The currency this company reports in, from whichever field holds it."""
        if self.base_currency_id:
            return self.base_currency
        return Currency.objects.filter(is_base=True).first()

    def fiscal_year_bounds(self, on_date):
        """The fiscal year (start, end) containing `on_date`."""
        start_year = on_date.year if on_date.month >= self.fiscal_year_start_month else on_date.year - 1
        start = datetime.date(start_year, self.fiscal_year_start_month, 1)
        end = datetime.date(start_year + 1, self.fiscal_year_start_month, 1) - datetime.timedelta(days=1)
        return start, end


from .attachments import Attachment  # noqa: E402,F401
from .customfields import CustomField  # noqa: E402,F401
from .errors import ServerError  # noqa: E402,F401
from .history import RecordEvent  # noqa: E402,F401
from .ledger_log import LedgerChange  # noqa: E402,F401
from .chatter import FollowUp, Note  # noqa: E402,F401
from .saved_filters import SavedFilter  # noqa: E402,F401
from .licences import Licence  # noqa: E402,F401
from .roles import KeptCredential, RoleProposal  # noqa: E402,F401
from .second_factor import GuardedRight, RecoveryCode, SecondFactor  # noqa: E402,F401
from .api_keys import ApiKey, ApiKeyUse, Integration  # noqa: E402,F401
from .schedule import ScheduledRun  # noqa: E402,F401
from .downtime import DowntimeBook, SpoiledLeaf  # noqa: E402,F401
from . import session_limits  # noqa: E402,F401  (its sign-in receiver)
from .notifications import Notification  # noqa: E402,F401
from .sign_ins import SignInEvent  # noqa: E402,F401  (and its sign-in and sign-out receivers)
from .preferences import Preference  # noqa: E402,F401
from .company_logo import CompanyLogo  # noqa: E402,F401
from .rules import Rule, RuleRun  # noqa: E402,F401
from .approval_stages import ApprovalStage, StageApproval  # noqa: E402,F401
from .whatsapp import WhatsAppMessage, WhatsAppOptIn, WhatsAppReceipt, WhatsAppTemplate  # noqa: E402,F401
