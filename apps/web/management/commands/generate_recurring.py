"""
What recurs is made by this command, run each morning with the checks:
every recurring invoice and every recurring journal entry whose day has
come, one per period behind, and every accrual's automatic reversal whose
day has come (apps.accounting.accruals), and each prepaid or deferred
schedule's monthly release whose month has ended (apps.accounting.prepaid). Nothing recurs by itself otherwise, and the
inbox says what is waiting until it runs.
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Issue the recurring invoices and take the recurring journal entries now due."

    def add_arguments(self, parser):
        parser.add_argument("--as-of", help="Run as if today were this date (YYYY-MM-DD).")

    def handle(self, *args, **options):
        from apps.accounting.accruals import post_due_reversals
        from apps.accounting.prepaid import release_due
        from apps.accounting.recurring import generate_due_journals
        from apps.sales.models import generate_due_invoices

        as_of = options["as_of"]
        # Each kind hands back the schedules it could not run and goes on; one refused invoice stopped the
        # whole morning before, the journals with it (O672).
        invoices, not_issued = generate_due_invoices(as_of=as_of)
        entries, not_taken = generate_due_journals(as_of=as_of)
        reversals, not_reversed = post_due_reversals(as_of=as_of)
        releases, not_released = release_due(as_of=as_of)
        for code, why in not_issued:
            self.stdout.write(f"{code} not issued: {why}")
        for code, why in not_taken:
            self.stdout.write(f"{code} not taken: {why}")
        for number, why in not_reversed:
            self.stdout.write(f"{number} not taken back: {why}")
        for code, why in not_released:
            self.stdout.write(f"{code} not released: {why}")
        refused = not_issued + not_taken
        self.stdout.write(f"{len(invoices)} invoice(s) issued, {len(entries)} journal entr"
                          f"{'y' if len(entries) == 1 else 'ies'} taken"
                          f"{f', {len(refused)} schedule(s) refused' if refused else ''}.")
        if reversals or not_reversed:
            self.stdout.write(f"{len(reversals)} accrual(s) taken back"
                              f"{f', {len(not_reversed)} refused' if not_reversed else ''}.")
        if releases or not_released:
            self.stdout.write(f"{len(releases)} prepaid or deferred release(s) posted"
                              f"{f', {len(not_released)} schedule(s) refused' if not_released else ''}.")
