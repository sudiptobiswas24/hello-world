"""
The way back (RUNBOOK.md, "Going back to the old system"): the opening position as at the close of a day, in
the import's own files, from the ledgers.

    python manage.py export_for_exit /srv/exit/2027-03-31 --as-of 2027-03-31

Writes parties, items, opening_balances, open_invoices, open_bills, opening_stock, open_sales_orders and
open_purchase_orders (.csv) and totals.txt into a new or empty directory. Every figure is read in one
transaction, read-only (on PostgreSQL REPEATABLE READ), so the files agree with each other while the plant
keeps posting. The files are then read back and footed to the ledger: where they disagree the command writes
totals.txt alone, saying where, and exits non-zero.
"""

import datetime
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.imports import exit as exit_export

WRITES = ("insert", "update", "delete", "create", "alter", "drop", "truncate", "replace")


def refuse_writes(execute, sql, params, many, context):
    """An export reads: a statement that would write is refused, on every database, before it runs."""
    if sql.lstrip().split(None, 1)[0].lower() in WRITES:
        raise CommandError(f"The exit export reads only; it was about to write: {sql[:80]}")
    return execute(sql, params, many, context)


class Command(BaseCommand):
    help = "Write the opening position as at a day in the import's own files, to go back to the old system."

    def add_arguments(self, parser):
        parser.add_argument("directory", help="Where the files go: a new or empty directory.")
        parser.add_argument("--as-of", required=True, help="The day, YYYY-MM-DD: the position at its close.")
        parser.add_argument("--opening-account", default="",
                            help="The account the files' documents stand against (default: the books' own, "
                                 "Settings, Books opening).")

    def handle(self, *args, directory, as_of, opening_account, **options):
        try:
            day = datetime.date.fromisoformat(as_of)
        except ValueError:
            raise CommandError(f"--as-of {as_of!r} is not a day; give it as YYYY-MM-DD.") from None
        if os.path.exists(directory) and (not os.path.isdir(directory) or os.listdir(directory)):
            raise CommandError(f"{directory} is not an empty directory: an exit export never writes over another.")
        with connection.execute_wrapper(refuse_writes), transaction.atomic():
            self._one_moment()
            from django.utils import timezone

            if day > timezone.localdate():
                raise CommandError(f"{day} has not closed yet; the position is as at a day that has.")
            account = self._opening_account(opening_account)
            export = exit_export.figures(day, account)
        os.makedirs(directory, exist_ok=True)
        written = exit_export.write(export, directory)
        lines, problems = exit_export.footing(export, directory)
        if problems:
            for path in written:
                os.remove(path)
        said = exit_export.totals(export, lines, problems, directory)
        if problems:
            raise CommandError(said + f"\nNothing but totals.txt was left in {directory}.")
        self.stdout.write(said)

    @staticmethod
    def _one_moment():
        """
        On PostgreSQL the reading is one snapshot, read-only: REPEATABLE READ asked as the transaction's first
        statement. Inside a transaction already begun (a test's) it cannot be asked and is not; the wrapper still
        refuses any write.
        """
        if connection.vendor != "postgresql":
            return
        if len(connection.atomic_blocks) == 1 and not connection.savepoint_ids:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SHOW transaction_isolation")
                level = cursor.fetchone()[0]
            if level != "repeatable read":
                raise CommandError(f"The export reads in one snapshot or not at all; the database gave {level}.")

    @staticmethod
    def _opening_account(code):
        from apps.accounting.models import Account, BooksOpening

        if code:
            account = Account.objects.filter(code=code).first()
            if account is None:
                raise CommandError(f"--opening-account: no account {code!r}.")
            return account
        books = BooksOpening.get()
        if books is None:
            raise CommandError("The books have no opening-balance account (Settings, Books opening): name the "
                               "account the files' documents stand against with --opening-account.")
        return books.opening_account
