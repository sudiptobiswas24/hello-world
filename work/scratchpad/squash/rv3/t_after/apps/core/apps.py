from django.apps import AppConfig
from django.db.models.signals import m2m_changed, post_migrate, pre_delete, pre_migrate, pre_save
from django.dispatch import Signal

# Sent, with the model as sender, as a bulk update takes the company's numbering row (numbering_before_an_update):
# Django sends no signal of its own for one. What audit_invariants watches a sign-in for, beside pre_save,
# pre_delete and m2m_changed.
bulk_update = Signal()
# And as a select_for_update() takes it (numbering_before_a_lock, O382).
row_lock = Signal()
# And as a bulk insert of rows with a unique key takes it (numbering_before_a_bulk_insert, O378).
bulk_insert = Signal()


def make_the_numbering_row(sender, using="default", **kwargs):
    """
    The company's numbering row stands before any number is asked for (O257). Made by a first number
    instead, two first numbers at once each insert it, each waits on the other's insert, and one ends
    as a deadlock: a database flushed and migrated again (a test's) would meet that on its first race.
    """
    from django.db import DatabaseError, transaction

    from .models import DocumentNumbering

    try:
        with transaction.atomic(using=using):
            DocumentNumbering.objects.using(using).get_or_create(pk=DocumentNumbering.ROW)
    except DatabaseError:
        pass  # migrating to before the table existed: its migration makes the row


def numbering_exempt(model):
    """
    Whether `model` is not a business record and takes no numbering row (O257): it says so with a
    `numbering_exempt` reason. Sign-in, sign-out and a session's refresh write such rows; held behind the
    numbering row, signing out waited the whole of a pay run (review_lockfirst F1). A model that does not say so
    is held.
    """
    return bool(getattr(model, "numbering_exempt", None))


def locked_behind_the_numbering_row(model):
    """
    Whether a lock of `model`'s rows comes after the company's numbering row (O257): every model's but the
    row's own, a migration's model, and one that is not a business record (numbering_exempt). The sequences
    too, though a number takes them behind it already (DocumentSequence.next_value): a sequence edited over the
    API or in the admin is held from read to write (lock_for_change), and that hold took the numbering row first
    in row_lock_query() before the compiler did.
    """
    from .models import DocumentNumbering

    return model is not None and model is not DocumentNumbering and model.__module__ != "__fake__" and \
        not numbering_exempt(model)


def written_behind_the_numbering_row(model):
    """
    Whether a save, a delete or a bulk update of `model`'s rows takes the company's numbering row first: what is
    locked behind it (locked_behind_the_numbering_row), but the sequences, written only behind it (a number
    holds it before its sequence, and an edit's hold before its save).
    """
    from .models import DocumentSequence, DocumentSequenceYear

    return locked_behind_the_numbering_row(model) and model not in (DocumentSequence, DocumentSequenceYear)


_UNIQUE_KEYS = {}


def unique_keys(model):
    """
    The unique keys of `model` beyond its pk that bind whatever a row holds: a field's unique=True (a one-to-one
    included), a UniqueConstraint with no condition, unique_together. A row made with one is held from its insert
    to commit, and another transaction making the same key waits on it (O378). A conditional constraint is left
    out, as the survey of 26 November left it: a number is given behind the numbering row, and a primary address
    or contact holds its party first (take_primary).
    """
    if model not in _UNIQUE_KEYS:
        from django.db.models import UniqueConstraint

        keys = [(field.name,) for field in model._meta.local_fields if field.unique and not field.primary_key]
        keys += [tuple(constraint.fields) for constraint in model._meta.constraints
                 if isinstance(constraint, UniqueConstraint) and constraint.condition is None and constraint.fields]
        keys += [tuple(together) for together in model._meta.unique_together]
        _UNIQUE_KEYS[model] = keys
    return _UNIQUE_KEYS[model]


def inserted_behind_the_numbering_row(model):
    """
    Whether an insert of `model`'s rows takes the company's numbering row first (O378): one written behind it whose
    rows carry a unique key beyond the pk. A transaction that made such a row and then took the numbering row
    waited for it holding the key, while a posting that held the numbering row and made the same key waited on
    that insert: PostgreSQL ends one of them as a deadlock. A row with no such key binds nothing another
    transaction makes, so a first sign-in waits for nothing.
    """
    return written_behind_the_numbering_row(model) and bool(unique_keys(model))


def numbering_before_a_write(sender, instance, **kwargs):
    """
    A save of a row that stood, or a delete, locks that row: it comes after the company's numbering row as
    every row lock does (O257, row_lock_query). A password reset saved the user, then locked a row, and held the
    user while it waited for the numbering row. A fresh insert comes after it where its row has a unique key
    (inserted_behind_the_numbering_row, O378: a tape specification made, and then its bill and plan locked), and
    not otherwise; nor a migration's row, nor a model that is not a business record (numbering_exempt). A model
    built with its key and saved runs an UPDATE, so a key set is held, adding or not (review_lockfirst F2).
    """
    from .models import numbering_first

    if kwargs.get("raw") or not written_behind_the_numbering_row(sender):
        return
    if instance.pk is None and not inserted_behind_the_numbering_row(sender):
        return
    numbering_first()


def numbering_before_an_update(update):
    """
    QuerySet.update(), wrapped (O384). A bulk update locks the rows it matches as a save of a row that stood does,
    and Django sends no signal for it, so it took no numbering row: a transaction that updated a row so and then
    took a number held that row while it waited for the numbering row, which a posting behind it held while it
    waited for the row, the shape O257 deadlocked on. It comes after the company's numbering row now, as every
    row lock does. A bulk delete sends pre_delete for each row it collects, which numbering_before_a_write
    answers. Not the numbering rows themselves, a migration's model, nor a model that is not a business record
    (numbering_exempt).
    """
    def update_behind_the_numbering_row(self, **kwargs):
        from .models import numbering_first

        if written_behind_the_numbering_row(self.model):
            bulk_update.send(sender=self.model)
            numbering_first()
        return update(self, **kwargs)

    update_behind_the_numbering_row.__wrapped__ = update
    update_behind_the_numbering_row.numbering_first = True
    return update_behind_the_numbering_row


def numbering_before_a_bulk_insert(bulk_create):
    """
    QuerySet.bulk_create(), wrapped (O378). Django sends no pre_save for a bulk insert, so rows with a unique key
    made so took no numbering row, where the same rows saved one by one do (numbering_before_a_write).
    """
    def bulk_create_behind_the_numbering_row(self, objs, *args, **kwargs):
        if inserted_behind_the_numbering_row(self.model):
            from .models import numbering_first

            bulk_insert.send(sender=self.model)
            numbering_first()
        return bulk_create(self, objs, *args, **kwargs)

    bulk_create_behind_the_numbering_row.__wrapped__ = bulk_create
    bulk_create_behind_the_numbering_row.numbering_first = True
    return bulk_create_behind_the_numbering_row


def numbering_before_a_lock(execute_sql):
    """
    SQLCompiler.execute_sql(), wrapped (O382). A select_for_update() of a business record comes after the
    company's numbering row, whoever asks for it and whether or not a row matches. Each lock took it by hand
    before: row_lock_query() for lock_rows() and every helper that locks through it, and a numbering_first()
    written before each select_for_update() of its own. One written without it was seen by the sentinel only
    where a test gave it a row to lock: the job-work challan's period was, once a test had an open period. In
    the plant, where the row stands, such a lock held its row while it waited for the numbering row, which a
    posting behind it held while it waited for the row: the shape O257 deadlocked on. Raw SQL is not compiled
    here; the one raw lock (accounting.money.hold_money_account) holds the numbering row itself.
    """
    def execute_behind_the_numbering_row(self, *args, **kwargs):
        if self.query.select_for_update and locked_behind_the_numbering_row(self.query.model):
            from .models import numbering_first

            row_lock.send(sender=self.query.model)
            numbering_first()
        return execute_sql(self, *args, **kwargs)

    execute_behind_the_numbering_row.__wrapped__ = execute_sql
    execute_behind_the_numbering_row.numbering_first = True
    return execute_behind_the_numbering_row


def kept_before_a_delete(delete):
    """
    Model.delete() and QuerySet.delete(), wrapped (O639): a record kept as it was made (core.models.kept_as_made)
    is refused before Django's collector, as the edit log refuses a login that has acted. Asked in pre_delete
    alone, a protected row answered first in the collector's words (a paid challan, a restatement), and the
    refusal came inside the collector's transaction, which opens no savepoint: the caller's was left to be rolled
    back. pre_delete (kept_as_made_deleted) still asks what a cascade takes with something else. A model's own
    delete() that refuses in its own words says them first.
    """
    def delete_unless_kept(self, *args, **kwargs):
        from django.db.models import QuerySet

        from .models import kept_as_made_deleted

        if not isinstance(self, QuerySet):
            kept_as_made_deleted(type(self), self)
        elif getattr(self.model, "WRITTEN_AFTER", None) is not None and self._fields is None \
                and not self.query.is_sliced:
            # One row is enough to refuse; deleting nothing deletes nothing. A sliced or values() query is
            # refused by Django's own words.
            for row in self.order_by()[:1]:
                kept_as_made_deleted(self.model, row)
        return delete(self, *args, **kwargs)

    delete_unless_kept.__wrapped__ = delete
    delete_unless_kept.kept_as_made = True
    return delete_unless_kept


def keeps_what_was_made(function):
    """Whether this Model.delete() or QuerySet.delete(), or one it wraps (the edit log's), is kept_before_a_delete."""
    while function is not None:
        if getattr(function, "kept_as_made", False):
            return True
        function = getattr(function, "__wrapped__", None)
    return False


def holds_the_numbering_row_first(function):
    """
    Whether this QuerySet.update(), QuerySet.bulk_create() or SQLCompiler.execute_sql(), or one it wraps (the edit
    log wraps the first two, apps.core.history), is ours.
    """
    while function is not None:
        if getattr(function, "numbering_first", False):
            return True
        function = getattr(function, "__wrapped__", None)
    return False


def numbering_before_a_link(sender, action, **kwargs):
    """A many-to-many row added or removed locks its rows, after the numbering row (O257), unless exempt."""
    if action in ("pre_add", "pre_remove", "pre_clear") and not numbering_exempt(sender):
        from .models import numbering_first

        numbering_first()


# Django's own infrastructure, which a sign-in, a sign-out and a session's refresh write: marked here because
# their classes are not ours to edit (O257, review_lockfirst F1). Each of our models says it on its class.
DJANGO_INFRASTRUCTURE = {
    "sessions.Session": "a session, saved and deleted by every sign-in, sign-out and refresh",
    "admin.LogEntry": "the admin's own log of what it did",
    "contenttypes.ContentType": "Django's table of models",
    "auth.Permission": "Django's table of rights",
    "auth.Group": "a role, given and read at sign-in",
    "auth.User": "a login, stamped at sign-in (last_login) and by a password change",
}


def mark_django_infrastructure():
    from django.apps import apps

    for label, reason in DJANGO_INFRASTRUCTURE.items():
        try:
            model = apps.get_model(label)
        except LookupError:
            continue
        model.numbering_exempt = reason
        for field in model._meta.many_to_many:
            field.remote_field.through.numbering_exempt = f"{label}'s {field.name}: {reason}"


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    label = "core"

    def ready(self):
        from django.conf import settings

        post_migrate.connect(make_the_numbering_row, sender=self, dispatch_uid="apps.core.numbering_row")
        # A database that stopped part-way through the history the squash replaced is refused before anything runs:
        # by the database check `manage.py migrate` runs first, and at pre_migrate for a call that skips the checks.
        from django.core.checks import Tags, register

        from .squash_guard import a_history_stopped_part_way, refuse_a_history_stopped_part_way

        register(a_history_stopped_part_way, Tags.database)
        pre_migrate.connect(refuse_a_history_stopped_part_way, sender=self, dispatch_uid="apps.core.squash_guard")
        mark_django_infrastructure()
        pre_save.connect(numbering_before_a_write, weak=False, dispatch_uid="apps.core.numbering_before_save")
        from .models import correction_stands, kept_as_made, kept_as_made_deleted

        # Shared rule C: once made, a void, cancellation or reversal is not undone or moved by any save (O637).
        pre_save.connect(correction_stands, weak=False, dispatch_uid="apps.core.correction_stands")
        # Shared rule D, after it: a record that names what is written after it is made keeps the rest (O639).
        pre_save.connect(kept_as_made, weak=False, dispatch_uid="apps.core.kept_as_made")
        pre_delete.connect(numbering_before_a_write, weak=False, dispatch_uid="apps.core.numbering_before_delete")
        pre_delete.connect(kept_as_made_deleted, weak=False, dispatch_uid="apps.core.kept_as_made_deleted")
        m2m_changed.connect(numbering_before_a_link, weak=False, dispatch_uid="apps.core.numbering_before_link")
        from django.db.models.query import QuerySet
        from django.db.models.sql.compiler import SQLCompiler

        if not holds_the_numbering_row_first(QuerySet.update):
            QuerySet.update = numbering_before_an_update(QuerySet.update)
        if not holds_the_numbering_row_first(QuerySet.bulk_create):
            QuerySet.bulk_create = numbering_before_a_bulk_insert(QuerySet.bulk_create)
        # Before the sentinel, which wraps it in turn and so sees the numbering row taken before the rows.
        if not holds_the_numbering_row_first(SQLCompiler.execute_sql):
            SQLCompiler.execute_sql = numbering_before_a_lock(SQLCompiler.execute_sql)
        from django.db.models import Model

        # Shared rule D's delete, before the collector (O639); the edit log wraps QuerySet.delete over it.
        for owner in (Model, QuerySet):
            if not keeps_what_was_made(owner.delete):
                owner.delete = kept_before_a_delete(owner.delete)

        if getattr(settings, "LOCK_ORDER_SENTINEL", False):
            from apps.core import lock_order

            lock_order.install()

        # The edit log (apps/core/history.py): every save, delete, link and bulk write of a record, at the model
        # layer, so no path through the ORM goes around it; after the sentinel, whose
        # wrappers it wraps. Not a setting: it cannot be switched off.
        from apps.core import history, ledger_log

        history.install()
        ledger_log.install()
        # The application's role given rows to read and write and nothing more, at every migrate (as the owner).
        post_migrate.connect(ledger_log.grant_after_migrate, sender=self, dispatch_uid="apps.core.grant_app_role")
