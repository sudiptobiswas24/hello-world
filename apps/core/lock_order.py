"""
The lock order as data, and under tests a sentinel that holds every
transaction to it.

apps.core.models writes the order down in words beside lock_rows(). Two
deadlocks got past it after it was written (O137, O169), each found by a
reviewer one pair at a time: a path took an order after a document, or a
second order after the stock it had moved. Here the order is a list, and
with settings.LOCK_ORDER_SENTINEL on (the test settings; never production)
every row a transaction locks is ranked as it is taken: lock_rows(),
lock_in_turn(), @serialised and any other select_for_update(). Taking a
row of an earlier rank after a later one raises LockOrderViolation, and
so does taking a row of one model after a later row of the same model:
two orders, an invoice and the note on it, are taken in key order.

A row already held is not taken again, so re-locking it is never a
violation; nor is a row this transaction made, which no other can see
until it commits (the second note of a return that debits two bills). A
model not in LOCK_ORDER is ranked against nothing, but its own rows are
still taken in key order: two landed costs onto the same two receipt
lines listed the other way round deadlocked on their stock positions, an
unranked model, unseen (O182).

It sees the lock wherever a statement takes one (O184): a
select_for_update(), and the tables it joins under select_related() (the
pks read back, or read again when the query names none, as
values_list("code") does); an update(), and so every save() of a row
that already stood; a delete(). Those three, new, are left out of its
view for the models UNSEEN names, each with its reason, and only for
them: a select_for_update() of any model is checked as it always was.
"""
import json
import os
import re
import threading
import traceback

# Earliest first; the position is the rank. Each model is its own rank, and
# rows of one model are taken in key order.
LOCK_ORDER = (
    # 0. the company's numbering row (O257), first: it is held to commit by every transaction that takes a
    #    document number, before the type's sequence (GUARDED), so it is company-wide, and anything taken
    #    before it is held while every other numbering waits. Ranked after the stock and before the period
    #    (25 October), a note numbered first and then refunded through a bank took the bank FOR SHARE after
    #    it (hold_money_account), which PostgreSQL alone showed (the gate's O261 fuzz). Every document that
    #    numbers takes it as the first lock of its outermost transaction (@serialised, numbering models);
    #    what it then posts follows it. The cost, accepted: postings that number run one at a time. Every
    #    select_for_update() of a business record takes it first at the compiler (O382), as a save, a delete and
    #    a bulk update do, whether or not a row matches. So the ranks below order transactions that already run
    #    one at a time behind it: a pair of them taken out of order where no test reaches (a period or a shelf
    #    row a fixture never made) goes unseen, and cannot deadlock on them. An insert of a row with a unique key
    #    beyond its pk takes it first, saved or in bulk (O378, apps.core.apps.inserted_behind_the_numbering_row):
    #    another transaction holding the numbering row and making the same key waited on that insert, while this one
    #    waited for the numbering row. What can still come before it is raw SQL, and an insert around the hooks (a
    #    row saved raw), which is refused when the numbering row follows (made() and taken()).
    "core.documentnumbering",
    # 1. a purchase order, then a sales order (a drop-ship receipt ships
    #    the customer's order)
    "purchasing.purchaseorder",
    "sales.salesorder",
    # 2. an order's lines
    "purchasing.purchaseorderline",
    "sales.salesorderline",
    # 3. the customer whose credit limit is weighed, then a payment it made
    #    or is paid: an allocation holds the payment before the invoice or
    #    bill it settles (every path the survey of 14 October saw)
    "core.party",
    "accounting.payment",
    # 3c. a person, after a payment from or to them and before the account it moves money through (O374, the
    #     survey of 16 November on PostgreSQL over hr, accounting, e2e and the piecework settlements): a gratuity
    #     or an advance holds its payment, then the person; the demo pays a claim through a bank holding its
    #     people; a pay run holds its people, then their slips. A receipt from a person holds them (the payment
    #     check hr.shortfalls.hold_the_payer) before its bank is shared: Payment.post asks its checks first.
    #     Asked after the bank, as before, the receipt was refused 41 times on PostgreSQL alone (g43), where the
    #     bank is shared FOR SHARE and SQLite takes no lock for the sentinel to see.
    "hr.employee",
    # 3b. an account, after the payment that moves money through it (O258, the survey of 24 October
    #     over accounting, sales, purchasing, hr, inventory and e2e on PostgreSQL): a payment posting
    #     holds itself, then shares its bank account (accounting.money.hold_money_account), and the
    #     party is held before either; after it, every path seen took a sales invoice (dunning), the
    #     period, or rows ranked nowhere. A remittance took its liability account before its payment,
    #     the one pair the other way round, and takes the payment first now.
    "accounting.account",
    # 3a. what a payment pays in payroll, after it (rereview 5, 6): Payment.void holds the payment
    #     and its follow-up the bank file or the slip; paying a file or a slip and returning a
    #     transfer take the money first (hr.payroll.hold_the_money_first), then the file, the
    #     transfer on it, then the slips.
    "hr.salarytransferfile",
    "hr.salarytransfer",
    "hr.payslip",
    # 4. the documents that move against an order: receipts, then
    #    deliveries (a drop-ship receipt makes the delivery), then bills,
    #    then invoices. A return is a delivery or receipt, a note a bill or
    #    invoice, and is made after the document it corrects: key order.
    "purchasing.goodsreceipt",
    "sales.delivery",
    "purchasing.bill",
    "sales.invoice",
    # 5. those documents' lines
    "purchasing.goodsreceiptline",
    "sales.deliveryline",
    "purchasing.billline",
    "sales.invoiceline",
    # 6. the stock they move, last (O182): a delivery or receipt holds its
    #    lines before the shelves, and a return the invoices or bills it
    #    corrects before the goods come back. Rows in key order, so two
    #    landed costs onto the same two receipt lines take them alike.
    "inventory.stockposition",
    # 7. the period an entry is posted into, read under lock as the entry
    #    posts: after the stock the document moved
    "accounting.accountingperiod",
)

RANK = {label: rank for rank, label in enumerate(LOCK_ORDER)}
FIRST = LOCK_ORDER[0]

# Seen locking in the same transactions as the models above (the survey of
# the suite, 10 October), and left unranked, each for its reason. Ranking
# one makes every path that takes it beside a trading document answer to
# the sentinel: the next to do is inventory.stockposition, seen both
# before and after sales orders, purchase orders, receipts and bill lines.
UNRANKED = {
    "accounting.journalentry": "a row the posting makes in the same transaction, then locked; a reversal takes its "
                               "own. Seen both ways round sales.invoice (14 October), not ranked",
    "core.documentsequence": "one row per document type, taken by the document numbering it, before and after "
                             "documents and lines alike (14 October); ranks by type, not by document. Taken "
                             "only behind core.documentnumbering (GUARDED), which is ranked",
}


class LockOrderViolation(AssertionError):
    """A transaction took a row the written lock order puts before one it already held."""


class LockedOutsideATransaction(AssertionError):
    """
    A row locked where no transaction the code opened holds it.

    On PostgreSQL that is a 500 ("select_for_update cannot be used outside
    of a transaction"); on SQLite, which ignores select_for_update, nothing
    at all, so the suite on SQLite passed a job-work loss that PostgreSQL
    refused on its first call. Inside a TestCase only the test's own block
    is open, which no request in production has; that counts as outside.
    """


def _state(connection):
    state = getattr(connection, "_lock_order_state", None)
    if state is None:
        state = connection._lock_order_state = {"held": set(), "top": None, "taken": [], "keys": {},
                                                "shared": set()}
    return state


def _in_a_transaction_of_its_own(connection):
    """Inside an atomic block the code opened, not only a TestCase's own."""
    return any(not getattr(block, "_from_testcase", False) for block in connection.atomic_blocks)


def _where():
    # Not execute_as_itself, the wrapper every command runs inside (apps.core.history), manage.py test included: it
    # is never the site, and under the test runner it stood in a message for a test's own code (O378).
    frames = [f for f in traceback.extract_stack()[:-3]
              if "/apps/" in f.filename and "lock_order.py" not in f.filename and "/tests" not in f.filename
              and f.name != "execute_as_itself"]
    return " < ".join(f"{f.filename.split('/apps/')[-1]}:{f.lineno} {f.name}" for f in reversed(frames[-4:]))


_SURVEY = os.environ.get("LOCK_ORDER_SURVEY")
_seen = set()
_survey_lock = threading.Lock()


def _survey(kind, *key):
    """
    Record a pair once per process and site (settings LOCK_ORDER_SURVEY=dir): what the ranks are decided from.

    Per site, not per pair: kept once per pair, the first path to take it was the only one written down, and a
    second path taking the same two models (another caller, perhaps the other way round) was never seen (O373).
    A rank is decided from every path that takes the pair.
    """
    where = _where()
    with _survey_lock:
        if (kind, *key, where) in _seen:
            return
        _seen.add((kind, *key, where))
        with open(os.path.join(_SURVEY, f"{os.getpid()}.jsonl"), "a") as out:
            out.write(json.dumps([kind, *key, where]) + "\n")


# The models whose locks by update(), save(), delete() or a join, and, for
# an unranked one, the key order of its own rows, the sentinel does not look
# at: what the survey of the whole suite on 14 October found there, each
# with its reason, for the register (docs/RISKS.md) to take off one by one
# (O184). A ranked model's select_for_update() is checked whatever this
# says, as it was before any of it was seen.
UNSEEN = {
    "core.address": "take_primary() clears a party's other primaries after the row it saves, rows of one model "
                    "out of key order; harmless, because every write of a party's addresses holds the party "
                    "first (locked_before_it, take_primary), so two never overlap (review F9)",
    "core.contact": "take_primary(), as core.address",
}

# Rows taken only behind one row of another model, which every transaction taking them holds first: two
# transactions never hold two of them each, so the order they are taken in among themselves decides
# nothing. Without the guard held, they are taken in key order as any unranked model's; and the guard
# taken after one of them is refused, as a row of an earlier rank after a later one is (O257).
GUARDED = {
    # A document numbering a second document type inside its own transaction takes that type's row
    # after its own, in no fixed order between types (sales.Invoice.post): behind the company's
    # numbering row (DocumentSequence.next_value), one transaction numbers at a time.
    "core.documentsequence": "core.documentnumbering",
    "core.documentsequenceyear": "core.documentnumbering",
    # A party's bank account made primary clears the party's other primary after the row it saves (take_primary),
    # its party held first by both (locked_before_it): out of key order only behind the party (g102b).
    "core.partybankaccount": "core.party",
}

# How a statement took its rows: a select_for_update() names them; the rest
# are what O184 found the sentinel could not see.
SELECTED, JOINED, UPDATED, DELETED = "select_for_update", "joined", "update", "delete"
# And raw SQL taking rows FOR SHARE, which no statement the ORM compiles does (O228:
# accounting.money.hold_money_account holds a bank account so).
SHARED = "for_share"
_RAW_SHARE = re.compile(r"\bFOR\s+(KEY\s+)?SHARE\b", re.I)
_RAW_FROM = re.compile(r'\bFROM\s+(?:"?\w+"?\.)?"?(\w+)"?', re.I)  # "public"."sales_invoice" is sales_invoice
_RAW_KEYS = re.compile(r'\bWHERE\s+(?:"?\w+"?\.)?"?id"?\s*(?:=\s*%s|IN\s*\(((?:\s*%s\s*,?)+)\))', re.I)


def taken(connection, label, pks, how=SELECTED):
    """Rank the rows `label` `pks` (None: not known) just locked on `connection`, by `how`."""
    if not connection.in_atomic_block or not _in_a_transaction_of_its_own(connection):
        if how in (UPDATED, DELETED):
            return  # a statement of its own: its lock ends with it
        if _SURVEY:
            _survey("outside", label)
            return
        raise LockedOutsideATransaction(
            f"{label} locked outside any transaction the code opened, at {_where()}: "
            f"the lock is gone when the statement ends. Open one where the decision is made.")
    if label in UNSEEN and (how != SELECTED or label not in RANK):
        return
    state = _state(connection)
    for pk in (pks if pks is not None else [None]):
        if (label, pk) in state["held"]:
            # Shared, then taken for itself: an upgrade, and two transactions upgrading one shared row each
            # wait for the other's share (O228 review F5). A row held for itself already is held.
            if how != SHARED and pk is not None and (label, pk) in state.get("shared", ()):
                message = (f"{label} {pk} taken ({how}) after this transaction shared it: an upgrade from a share, "
                           "which two at once deadlock on. Take it for update from the first (apps.core.lock_order)")
                if _SURVEY:
                    _survey("violation", label, label, how)
                    continue
                raise LockOrderViolation(message)
            continue
        if how == SHARED and pk is not None:
            state.setdefault("shared", set()).add((label, pk))
        _guard_first(state, label, pk, how)
        if label == FIRST:
            before = [taken_label for taken_label in dict.fromkeys(state["taken"])
                      if taken_label != FIRST and not _exempt(taken_label)]
            if before:
                # Ranked or not, nothing comes before it: the numbering row is held to commit, and a row taken
                # first is held while every other numbering waits on it. A lot taken before it, ranked nowhere,
                # passed unseen, and a recall's lift deadlocked with a verdict on PostgreSQL (O257).
                message = (f"{label} {pk} locked after {before[0]} ({how}): the numbering row is the first lock "
                           "of a transaction that numbers (apps.core.lock_order)")
                if _SURVEY:
                    _survey("violation", before[0], label, how)
                else:
                    raise LockOrderViolation(message)
            if state.get("made_first"):
                # A row made is held to commit, and another transaction making its key waits on it: one holding the
                # numbering row and making the same key (a batch code typed twice, a party imported as another
                # posting makes it) waited on this one, which then waited for the numbering row. PostgreSQL ends
                # one as a deadlock; SQLite takes no row lock, so only this sees it (O378). The write hooks take it
                # before every such insert they see; this one went around them.
                made_label, keys, where = state["made_first"][0]
                message = (f"{label} {pk} locked after this transaction made a {made_label} row, at {where}: its "
                           f"unique key ({keys}) is held from the insert to commit, and a transaction holding the "
                           "numbering row that makes the same key waits on it while this one waits for the numbering "
                           "row. A save or a bulk insert takes it first (apps.core.apps.inserted_behind_the_numbering_"
                           "row); made around them, take numbering_first() before it (O378)")
                if _SURVEY:
                    _survey("made_before_first", made_label, keys, where)
                else:
                    raise LockOrderViolation(message)
        rank = RANK.get(label)
        if _SURVEY:
            for earlier in dict.fromkeys(state["taken"]):
                if earlier != label:
                    _survey("pair", earlier, label)
        if pk is not None:
            state["held"].add((label, pk))
        state["taken"].append(label)
        if rank is None:
            # Ranked against nothing, but its own rows in key order (O182). Shared rows wait for no
            # other share, so a share is not held to key order (a transfer from bank 5 to bank 3).
            last = state["keys"].get(label)
            if pk is not None and last is not None and pk < last and how != SHARED and \
                    not (label in GUARDED and _holds(state, GUARDED[label])):
                message = (f"{label} {pk} locked after {label} {last} ({how}): rows of one model are "
                           f"taken in key order (apps.core.lock_order)")
                if _SURVEY:
                    _survey("violation", label, label, how)
                    continue
                raise LockOrderViolation(message)
            if pk is not None and (last is None or pk > last):
                state["keys"][label] = pk
            continue
        top = state["top"]
        mine = (rank, pk if pk is not None else 0)
        if top is not None and (rank < top[0] or (pk is not None and rank == top[0] and pk < top[1]
                                                   and how != SHARED)):
            message = (f"{label} {pk} locked after {LOCK_ORDER[top[0]]} {top[1]} ({how}): "
                       f"against the lock order in apps.core.lock_order")
            if _SURVEY:
                _survey("violation", LOCK_ORDER[top[0]], label, how)
                continue
            raise LockOrderViolation(message)
        if top is None or mine > top:
            state["top"] = mine


_GUARDS = frozenset(GUARDED.values())


def _exempt(label):
    """A model that is not a business record (numbering_exempt): taken before the numbering row, it waits for none."""
    from django.apps import apps

    try:
        app_label, model_name = label.split(".")
        return bool(getattr(apps.get_model(app_label, model_name), "numbering_exempt", None))
    except (LookupError, ValueError):
        return False


def _guard_first(state, label, pk, how):
    """Refuse a guard taken, or made, after a row it guards: the guard is held first, or it guards nothing."""
    if label not in _GUARDS or _holds(state, label):
        return
    behind = sorted({held for held, _pk in state["held"] if GUARDED.get(held) == label})
    if not behind:
        return
    message = (f"{label} {pk} locked after {behind[0]} ({how}), a row taken only behind it: "
               f"hold {label} first (apps.core.lock_order GUARDED)")
    if _SURVEY:
        _survey("violation", behind[0], label, how)
        return
    raise LockOrderViolation(message)


def _holds(state, label):
    """Whether this transaction holds a row of `label`."""
    return any(held == label for held, _pk in state["held"])


def raw_shared_lock(execute, sql, params, many, context):
    """
    An execute wrapper: a raw statement that takes rows FOR SHARE, ranked as
    it is taken (O228). The ORM compiles no FOR SHARE, so nothing it sends is
    counted twice; the keys are read off `WHERE id = %s` or `id IN (...)`,
    and are not known otherwise.
    """
    result = execute(sql, params, many, context)
    if not many and isinstance(sql, str) and _RAW_SHARE.search(sql):
        table = _RAW_FROM.search(sql)
        label = _tables().get(table.group(1)) if table else None
        if label is not None:
            keys = _RAW_KEYS.search(sql)
            count = 1 if keys and keys.group(1) is None else (keys.group(1).count("%s") if keys else 0)
            pks = sorted(list(params or [])[:count]) if count else None
            taken(context["connection"], label, pks, how=SHARED)
    return result


_TABLES = {}


def _tables():
    if not _TABLES:
        from django.apps import apps

        _TABLES.update({model._meta.db_table: model._meta.label_lower for model in apps.get_models()})
    return _TABLES


def _snapshot(connection):
    state = _state(connection)
    return {"held": set(state["held"]), "top": state["top"], "taken": list(state["taken"]),
            "keys": dict(state["keys"]), "shared": set(state.get("shared", ())),
            "made_first": list(state.get("made_first", ()))}


def made(connection, label, pks, model=None):
    """
    Rows this transaction made: no other can see them until it commits, so taking them waits for nothing. The first
    made with a unique key before the numbering row is noted, for taken() to refuse the numbering row after it
    (O378); not a migration's (`model`, _historical), which runs alone.
    """
    if connection.in_atomic_block and _in_a_transaction_of_its_own(connection):
        from .apps import unique_keys

        state = _state(connection)
        if pks and model is not None and not state.get("made_first") and label != FIRST and \
                not _holds(state, FIRST) and unique_keys(model) and not _exempt(label) and not _historical(model):
            state["made_first"] = [(label, "; ".join(", ".join(key) for key in unique_keys(model)),
                                    _where() or "a test's own code")]
        for pk in pks:
            if pk is not None and (label, pk) not in state["held"]:
                # Made is held, and another making the same key waits on it: a guard made after a row it
                # guards is that row's lock first (O257).
                _guard_first(state, label, pk, "insert")
                state["held"].add((label, pk))


def forget(connection):
    connection._lock_order_state = None


def _named_keys(query):
    """The pks a statement's filter names outright (pk=, pk__in=[...]): what save() and a delete send."""
    from django.db.models.lookups import Exact, In

    where = query.where
    if where.connector != "AND" or where.negated or len(where.children) != 1:
        return None
    lookup = where.children[0]
    if getattr(getattr(lookup, "lhs", None), "target", None) is not query.get_meta().pk:
        return None
    if isinstance(lookup, Exact) and not hasattr(lookup.rhs, "resolve_expression"):
        return [lookup.rhs]
    if isinstance(lookup, In) and isinstance(lookup.rhs, (list, tuple, set, frozenset)):
        return list(lookup.rhs)
    return None


def _keys_matched(compiler_, query, in_order=False):
    """The pks `query`'s filter matches, read with a plain select: the rows its UPDATE or DELETE will lock."""
    from django.db.models.sql.constants import MULTI
    from django.db.models.sql.query import Query

    named = _named_keys(query)
    if named is not None:
        return list(named) if in_order else sorted(named)
    select = query.chain(klass=Query)
    select.select_for_update = False
    select.select_related = False
    if not in_order:
        select.clear_ordering(force=True)
    select.extra = {}
    select.select = ()
    select.default_cols = False
    select.add_fields([query.get_meta().pk.name])
    # Unlogged: a test counting the queries a screen makes counts the screen's, not the sentinel's.
    connection, logged = compiler_.connection, compiler_.connection.force_debug_cursor
    connection.force_debug_cursor = False
    try:
        rows = select.get_compiler(compiler_.using).execute_sql(MULTI)
        keys = [row[0] for chunk in (rows or ()) for row in chunk]
        # A select_for_update() takes its rows in the order it reads them (its order_by): read back
        # in that order, not sorted, or a lock in descending key order passed as one in key order
        # (review F8). An UPDATE or DELETE has no order of its own: its rows count as taken in key order.
        return keys if in_order else sorted(keys)
    finally:
        connection.force_debug_cursor = logged


def _joined(compiler_, rows):
    """(label, pks) for each table a select_for_update() joins under select_related() and so locks too."""
    of = set(compiler_.query.select_for_update_of)
    found = []

    def walk(infos, path):
        for info in infos or ():
            field = info["field"]
            name = field.related_query_name() if info.get("reverse") else field.name
            here = f"{path}__{name}" if path else name
            model = info["model"]
            index = next((i for i in info["select_fields"]
                          if getattr(compiler_.select[i][0], "target", None) is model._meta.pk), None)
            if index is not None and (not of or here in of):
                found.append((model._meta.label_lower, [row[index] for row in rows if row[index] is not None]))
            walk(info.get("related_klass_infos"), here)

    walk((compiler_.klass_info or {}).get("related_klass_infos"), "")
    return found


def _historical(model):
    """
    A migration's own model (apps.get_model in a RunPython step). A data migration runs alone, on one
    connection, at deploy: two of it never wait on each other, so the order it writes in decides nothing.
    Checking it made every migration test that passes through manufacturing 0078 fail on an update
    out of key order (g21's mig lane), a deadlock no one can meet.
    """
    return model.__module__ == "__fake__"


def install():
    """Rank every row lock and forget at each transaction's end: tests only."""
    from django.db import connections, transaction
    from django.db.models import QuerySet
    from django.db.models.signals import post_save
    from django.db.models.sql import compiler
    from django.db.models.sql.constants import MULTI, SINGLE

    if getattr(compiler.SQLCompiler, "_lock_order_installed", False):
        return
    execute_sql = compiler.SQLCompiler.execute_sql

    def checked_execute_sql(self, result_type=MULTI, *args, **kwargs):
        result = execute_sql(self, result_type, *args, **kwargs)
        if not self.query.select_for_update or result_type not in (MULTI, SINGLE) or \
                _historical(self.query.model):
            return result
        pk_field, base = self.query.model._meta.pk, self.query.get_initial_alias()
        index = next((i for i, (expr, _sql, _alias) in enumerate(self.select or ())
                      if getattr(expr, "target", None) is pk_field and getattr(expr, "alias", None) == base), None)
        rows = []
        if result_type == MULTI:
            result = list(result)
            rows = [row for chunk in result for row in chunk]
        elif result is not None:
            rows = [result]
        if index is not None:
            pks = [row[index] for row in rows]
        else:
            # values_list("code"): the rows are locked all the same; read which (O184).
            try:
                pks = _keys_matched(self, self.query, in_order=True) if rows else []
            except Exception:  # an annotation or slice the plain select cannot carry: as before
                pks = None
        of = self.query.select_for_update_of
        if not of or "self" in of:
            taken(self.connection, self.query.model._meta.label_lower,
                  pks)
        for label, keys in sorted(_joined(self, rows), key=lambda pair: RANK.get(pair[0], len(RANK))):
            taken(self.connection, label, sorted(set(keys)), how=JOINED)
        return result

    def checked_writes(original, how):
        def checked(self, *args, **kwargs):
            connection = self.connection
            if connection.in_atomic_block and _in_a_transaction_of_its_own(connection) and \
                    self.query.model._meta.label_lower not in UNSEEN and not _historical(self.query.model):
                taken(connection, self.query.model._meta.label_lower, _keys_matched(self, self.query), how=how)
            return original(self, *args, **kwargs)
        return checked

    enter_atomic = transaction.Atomic.__enter__

    def checked_enter(self):
        connection = transaction.get_connection(self.using)
        nested = connection.in_atomic_block
        if not nested:
            # A transaction of its own from its first block. A commit hook (recall.lift) runs once
            # the transaction before it has committed but before Atomic.__exit__ returns, and so
            # inherited every row that one had held: a lift after a void of a recall was refused for
            # taking a lot below the one the void held, in a transaction it never shared (rereview 4).
            forget(connection)
        result = enter_atomic(self)
        # A savepoint's start, kept: rolled back to, the database lets go of every row taken after it,
        # and the sentinel kept them held and refused an earlier rank taken next (O228).
        started = nested and connection.savepoint_ids and connection.savepoint_ids[-1] is not None
        connection.__dict__.setdefault("_lock_order_savepoints", []).append(
            _snapshot(connection) if started else None)
        return result

    exit_atomic = transaction.Atomic.__exit__

    def checked_exit(self, exc_type, exc_value, tb):
        connection = transaction.get_connection(self.using)
        savepoints = connection.__dict__.get("_lock_order_savepoints") or [None]
        before = savepoints.pop()
        rolled_back = exc_type is not None or connection.needs_rollback
        try:
            return exit_atomic(self, exc_type, exc_value, tb)
        finally:
            if before is not None and rolled_back:
                connection._lock_order_state = before
            if not _in_a_transaction_of_its_own(connection):
                forget(connection)

    def on_save(sender, instance, created, using, **kwargs):
        if created:
            made(connections[using], instance._meta.label_lower, [instance.pk], model=sender)

    bulk_create = QuerySet.bulk_create

    def checked_bulk_create(self, objs, *args, **kwargs):
        objs = bulk_create(self, objs, *args, **kwargs)
        made(connections[self.db], self.model._meta.label_lower, [obj.pk for obj in objs], model=self.model)
        return objs

    # So the numbering row's wrapper beneath is found through this one (apps.core.apps.holds_the_numbering_row_first).
    checked_bulk_create.__wrapped__ = bulk_create

    def watch_raw_sql(sender, connection, **kwargs):
        if raw_shared_lock not in connection.execute_wrappers:
            connection.execute_wrappers.append(raw_shared_lock)

    from django.db.backends.signals import connection_created

    connection_created.connect(watch_raw_sql, weak=False, dispatch_uid="apps.core.lock_order.raw")
    for open_connection in connections.all(initialized_only=True):
        watch_raw_sql(None, open_connection)
    post_save.connect(on_save, weak=False, dispatch_uid="apps.core.lock_order.made")
    compiler.SQLCompiler.execute_sql = checked_execute_sql
    compiler.SQLUpdateCompiler.execute_sql = checked_writes(compiler.SQLUpdateCompiler.execute_sql, UPDATED)
    compiler.SQLDeleteCompiler.execute_sql = checked_writes(compiler.SQLDeleteCompiler.execute_sql, DELETED)
    QuerySet.bulk_create = checked_bulk_create
    compiler.SQLCompiler._lock_order_installed = True
    transaction.Atomic.__enter__ = checked_enter
    transaction.Atomic.__exit__ = checked_exit
