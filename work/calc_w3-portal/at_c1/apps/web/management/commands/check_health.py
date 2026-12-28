"""
The health checks from the command line: for a cron line whose failure
somebody is paged on, and for the morning after an update. Prints every
probe's answer and exits 1 when anything is wrong.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.web.health import integrity, server

MARK = {True: "ok  ", False: "FAIL", None: "??  "}


class Command(BaseCommand):
    help = "Check the books agree with themselves and the server is well. Reads; changes nothing."

    def handle(self, *args, **options):
        wrong = 0
        for finding in integrity(fresh=True)["findings"]:
            self.stdout.write(f"{MARK[finding['ok']]}  {finding['label']}: {finding['detail']}")
            for row in finding["rows"]:
                self.stdout.write(f"        {row['label']}")
            wrong += finding["ok"] is False
        state = server()
        self.stdout.write(f"{MARK[state['database'] == 'ok']}  Database: {state['database']}")
        if state["migrations_pending"] is not None:
            self.stdout.write(f"{MARK[not state['migrations_pending']]}  Migrations pending: {state['migrations_pending']}")
        self.stdout.write(f"{MARK[not state['disk_low']]}  Disk free: {state['disk_free_mb']} MB")
        kept = state["backups"]
        if kept["configured"]:
            self.stdout.write(f"{MARK[not kept['stale']]}  Newest backup: {kept['newest'] or 'none'}"
                              + (f", {kept['age_hours']} hours old" if kept["newest"] else "")
                              + f" ({kept['directory']})")
        else:
            self.stdout.write("??    Backups: BACKUP_DIR is not set, so their age is not checked")
        away = state["offsite"]
        if away["configured"]:
            self.stdout.write(f"{MARK[not away['stale']]}  Off-site copy: {away['said'] or 'none recorded'}")
        wal = state["archive"]
        if not wal["applies"]:
            self.stdout.write(f"{MARK[None]}  WAL archive: {wal['said']}")
        elif wal["configured"]:
            self.stdout.write(f"{MARK[wal['ok'] is True]}  WAL archive: {'; '.join(wal['problems']) or wal['said']}")
        proved = state["drill"]
        if proved["configured"]:
            # A drill overdue is said, not counted: the server is not broken for want of one.
            self.stdout.write(f"{MARK[None] if proved['stale'] else MARK[True]}  Restore drill: "
                              f"{proved['said'] or 'none recorded: docker compose run --rm backup drill'}")
        wrong += len(state["problems"])
        if wrong:
            raise CommandError(f"{wrong} check(s) failed.")
        self.stdout.write("Everything agrees.")
