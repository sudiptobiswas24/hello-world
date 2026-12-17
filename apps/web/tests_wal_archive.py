"""
g119: a restore to a moment. The db service archives every WAL segment beside the backups (deploy/archive_wal.sh),
each night takes a base backup and prunes the WAL no kept base backup needs (deploy/backup.sh), the off-site service
ships both every five minutes (deploy/offsite.sh), and deploy/restore_to_time.sh replays them to a minute. Before
this a disk lost at 18:00 lost everything since the 02:00 dump. The Health screen, the morning checks, check_health
and go_live_check ask PostgreSQL itself whether it archives (pg_stat_archiver).

The whole restore is proved by deploy/pitr_drill.sh on a scratch cluster (RUNBOOK.md, "Restoring to a moment"); the
tests here hold each part's refusals and the checks' verdicts. The verdicts are the table in calc_g119/scenarios.py.
"""

import datetime
import os
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest import skipUnless

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.imports.management.commands.go_live_check import checks

from .checks import _archive_failing
from .health import _archived_end, _replay_problems, archive, archive_verdict, server

DEPLOY = Path(settings.BASE_DIR) / "deploy"
NOW = datetime.datetime(2026, 12, 15, 6, 30, tzinfo=datetime.timezone.utc)
A, B = "00000001000000000000000A", "00000001000000000000000B"
PLANT = ZoneInfo("Asia/Kolkata")


def ago(minutes):
    return NOW - datetime.timedelta(minutes=minutes)


def tool(name, body, folder):
    path = folder / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class WhatPgStatArchiverSaysTests(SimpleTestCase):
    """
    Each row pg_stat_archiver and pg_control_checkpoint() can show, and whether it is a red line (now is 12:00 in the
    plant). O698: the write waited on is dated by the last checkpoint, whose redo pointer is where the WAL stood
    when it began; red only once that write has waited longer than archiving that works lets it. The table is
    worked by hand in calc_dep/o698_scenarios.py. Segment A (0A) ends at 0/B000000.
    """

    END = 0x0B000000

    def problems(self, mode="on", last_wal=A, last=None, failed_wal=None, failed=None, redo=None, began=None,
                 on=1, timeline=1, end=END, started=None, now=NOW):
        checkpoint = None if redo is None else (redo, began, on)
        return archive_verdict(mode, last_wal, last, failed_wal, failed, now, checkpoint=checkpoint, timeline=timeline,
                               archived_end=end, started=started)[0]

    def test_archive_mode_off_reads_not_archiving(self):
        self.assertEqual(self.problems(mode="off", last_wal=None),
                         ["PostgreSQL is not archiving its WAL: archive_mode is off"])

    def test_nothing_ever_archived_reads_not_archiving(self):
        self.assertEqual(self.problems(last_wal=None), ["PostgreSQL is not archiving its WAL: nothing has been archived"])

    def test_a_failure_since_the_last_success_is_red_however_fresh_the_writes(self):
        # Archiving failing for 20 minutes: red at once, whatever the checkpoint says.
        said = self.problems(last=ago(20), failed_wal=B, failed=ago(1), redo=0x0B000100, began=ago(1))
        self.assertEqual(said, [f"WAL archiving fails: {B} could not be archived at "
                                f"{timezone.localtime(ago(1)):%Y-%m-%d %H:%M} and nothing has been archived since "
                                "(docker compose logs db says why)"])

    def test_a_failure_archived_since_is_not(self):
        self.assertEqual(self.problems(last=ago(5), failed_wal=A, failed=ago(20)), [])

    def test_the_first_posting_after_a_quiet_night_is_not_red_while_its_segment_has_time(self):
        # Last archived at 22:10, the first posting at 11:58, a checkpoint at 11:59 with its redo inside 0B: due 12:09.
        self.assertEqual(self.problems(last=ago(13 * 60 + 50), redo=0x0B000100, began=ago(1)), [])
        # A checkpoint at 11:50:01 is due at 12:00:01, still not red at 12:00.
        self.assertEqual(self.problems(last=ago(13 * 60 + 50), redo=0x0B000100,
                                       began=ago(10) + datetime.timedelta(seconds=1)), [])

    def test_a_quiet_night_with_nothing_written_past_the_archive_is_not(self):
        self.assertEqual(self.problems(last=ago(9 * 60), redo=self.END, began=ago(9 * 60 - 3)), [])
        self.assertEqual(self.problems(last=ago(9 * 60)), [])

    def test_a_write_unarchived_ten_minutes_after_its_checkpoint_is_red(self):
        # Stopped quietly: written before a checkpoint at 11:49, still not archived at 12:00 (due 11:59).
        self.assertEqual(self.problems(last=ago(20), redo=0x0B000100, began=ago(11)),
                         [f"the WAL written before {timezone.localtime(ago(11)):%Y-%m-%d %H:%M} has not reached the "
                          f"archive, which ends at {A}, archived at {timezone.localtime(ago(20)):%Y-%m-%d %H:%M}: "
                          "a disk lost now loses everything after it"])

    def test_stopped_while_writes_go_on_is_red_five_minutes_after_a_checkpoint_past_a_finished_segment(self):
        # Archiving stopped 20 minutes ago (hung, no failure recorded); the redo two segments past the archive's end.
        self.assertEqual(len(self.problems(last=ago(20), redo=0x0D000040, began=ago(6))), 1)
        # A checkpoint that has just begun does not take it back: two segments wait and nothing was archived for 20.
        self.assertEqual(len(self.problems(last=ago(20), redo=0x0D000040, began=ago(1))), 1)
        # One segment waiting, its checkpoint 4 minutes old: not yet (due 12:01).
        self.assertEqual(self.problems(last=ago(20), redo=0x0C000040, began=ago(4)), [])
        # Two waiting in a burst the archiver is working through (it archived a minute ago): not red.
        self.assertEqual(self.problems(last=ago(1), redo=0x0D000040, began=ago(0.5)), [])
        self.assertEqual(self.problems(last=ago(9), redo=0x0D000040, began=ago(1)), [])

    def test_a_checkpoint_from_before_a_promotion_dates_nothing_on_the_new_timeline(self):
        self.assertEqual(self.problems(last=ago(60), redo=0x0D000040, began=ago(120), on=1, timeline=2), [])



class WhereTheArchivesEndIsUnknownTests(SimpleTestCase):
    """
    O704: wal/ cannot be listed and the last file archived is not a segment of this timeline (a base backup's .backup
    file, here). Each checkpoint used to reset the wait, so a hung archiver read green while the plant wrote. Worked
    in calc_dep2/o704_scenarios.py: the server up since before the .backup, nothing of the timeline archived 20
    minutes after it (the checkpoint its own records force, spread, archive_timeout, margin) is red.
    """

    BACKUP = "00000001000000000000000A.00000028.backup"
    UP = ago(3 * 24 * 60)
    problems = WhatPgStatArchiverSaysTests.problems

    def unknown(self, **given):
        return self.problems(**{"last_wal": self.BACKUP, "end": None, "redo": 0x0D000040, "started": self.UP} | given)

    def test_the_rows_case_hung_after_the_base_backup_with_postings_from_eight_is_red_by_twenty_past(self):
        # The plant's 12:00 is NOW: the .backup archived at 02:00:30, the archiver hung after it, postings from 08:00
        # and a checkpoint at each five-minute mark. Red from 02:20:30, and so at every minute of the morning.
        archived, eight = ago(9 * 60 + 59.5), ago(4 * 60)
        self.assertEqual(self.unknown(last=archived, began=archived + datetime.timedelta(minutes=4.5),
                                      now=archived + datetime.timedelta(minutes=19.5)), [])
        for minute in range(0, 121):
            now = eight + datetime.timedelta(minutes=minute)
            began = eight + datetime.timedelta(minutes=minute - minute % 5)
            with self.subTest(minute=minute):
                said = self.unknown(last=archived, began=began, now=now)
                self.assertEqual(said, [f"nothing of timeline 1 has reached the archive since {self.BACKUP}, archived at "
                                        f"{timezone.localtime(archived):%Y-%m-%d %H:%M}, though the checkpoint that "
                                        "follows it is archived within 20 minutes when archiving works: a disk lost now "
                                        "loses everything after it"])

    def test_nothing_archived_twenty_minutes_after_it_is_red_whatever_the_newest_checkpoint_says(self):
        self.assertEqual(len(self.unknown(last=ago(30), began=ago(20))), 1)
        # A checkpoint 14 minutes ago took this back before O704; the one the .backup forced was due by 11:50.
        self.assertEqual(len(self.unknown(last=ago(30), began=ago(14))), 1)
        self.assertEqual(len(self.unknown(last=ago(20.1), began=ago(1))), 1)

    def test_a_quiet_night_after_a_base_backup_is_not_red_while_the_checkpoint_after_it_has_time(self):
        self.assertEqual(self.unknown(last=ago(10), began=ago(20)), [])
        self.assertEqual(self.unknown(last=ago(20), began=ago(10.5)), [])
        # Restarted since (02:03, after the 02:00:30 .backup), quiet: the shutdown checkpoint waits for a write.
        self.assertEqual(self.unknown(last=ago(9 * 60 + 59.5), started=ago(9 * 60 + 56.6), began=ago(9 * 60 + 57)), [])

    def test_restarted_since_a_checkpoint_after_the_start_cannot_tell_until_it_has_waited_then_red(self):
        started, archived = ago(9 * 60 + 56.6), ago(9 * 60 + 59.5)
        said = self.unknown(last=archived, started=started, began=ago(3))
        self.assertEqual(said, [f"cannot tell whether the WAL reaches the archive: the database has written since it "
                                f"started at {timezone.localtime(started):%Y-%m-%d %H:%M} (a checkpoint at "
                                f"{timezone.localtime(ago(3)):%H:%M}), nothing of timeline 1 has been archived since "
                                f"{self.BACKUP} at {timezone.localtime(archived):%Y-%m-%d %H:%M}, and the archive's "
                                "wal/ folder cannot be listed here (RUNBOOK.md, \"Is it working\")"])
        self.assertIn("has not reached the archive", self.unknown(last=archived, started=started, began=ago(16))[0])

    def test_archiving_failing_for_twenty_minutes_is_red_at_once(self):
        self.assertIn("WAL archiving fails", self.unknown(last=ago(20), failed_wal=B, failed=ago(1), began=ago(1))[0])


class AfterACleanRestartTests(SimpleTestCase):
    """
    O708: a clean shutdown with archive_mode on finishes the segment it was writing, then writes the shutdown
    checkpoint at the start of the next one (redo END + 0x28, past the archive's end), archived only with the next
    write. After the restart that is the newest checkpoint, and it began before the server started: it dates nothing.
    Worked in calc_dep2/o708_scenarios.py. Restart at 23:00 (NOW is 12:00 the next day), started 23:00:10.
    """

    END = WhatPgStatArchiverSaysTests.END
    SEG = 16 * 2**20
    DOWN = ago(13 * 60)
    UP = DOWN + datetime.timedelta(seconds=10)
    problems = WhatPgStatArchiverSaysTests.problems

    def test_a_quiet_night_after_a_clean_restart_is_not_red(self):
        for minutes in (5, 11, 4 * 60, 8 * 60 + 59):
            with self.subTest(after=minutes):
                self.assertEqual(self.problems(last=self.DOWN, redo=self.END + 0x28, began=self.DOWN, started=self.UP,
                                               now=self.DOWN + datetime.timedelta(minutes=minutes)), [])

    def test_the_archiver_hung_after_the_restart_with_postings_from_eight_is_red_from_a_quarter_past(self):
        # A checkpoint at each five-minute mark from 08:05, its redo in the segment then being written; archive_timeout
        # finishes one segment each five minutes and nothing is archived after 23:00.
        eight = ago(4 * 60)
        for minute in range(0, 61):
            k = minute // 5
            redo, began = ((self.END + 0x28, self.DOWN) if k == 0 else
                           (self.END + (k - 1) * self.SEG + 0x40, eight + datetime.timedelta(minutes=5 * k)))
            with self.subTest(minute=minute):
                said = self.problems(last=self.DOWN, redo=redo, began=began, started=self.UP,
                                     now=eight + datetime.timedelta(minutes=minute))
                self.assertEqual(len(said), 0 if minute < 15 else 1)

    def test_stopped_twenty_minutes_ago_while_writing_is_still_red_with_the_server_up_since_before(self):
        up = ago(3 * 24 * 60)
        self.assertEqual(len(self.problems(last=ago(20), redo=0x0D000040, began=ago(6), started=up)), 1)
        self.assertEqual(len(self.problems(last=ago(20), redo=0x0D000040, began=ago(1), started=up)), 1)

    def test_segments_finished_before_the_shutdown_and_not_archived_are_still_red(self):
        for redo in (self.END + 2 * self.SEG + 0x28, self.END + self.SEG + 0x28):
            with self.subTest(redo=hex(redo)):
                self.assertEqual(len(self.problems(last=ago(60), redo=redo, began=ago(31), started=ago(30))), 1)


class WhereTheArchiveEndsTests(SimpleTestCase):
    """_archived_end: the newest whole segment of this timeline beside the backups, else pg_stat_archiver's name."""

    def setUp(self):
        self.backups = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.backups, True)
        (self.backups / "wal").mkdir()

    def test_the_newest_segment_of_this_timeline_on_the_disk_and_nothing_else(self):
        for name in (A, B, "00000002000000000000000F", f".{B}.part", "00000001000000000000000C.00000028.backup",
                     "00000002.history"):
            (self.backups / "wal" / name).write_bytes(b"x")
        # A .backup file archived last says nothing; the disk says 0B, which ends at 0/C000000.
        self.assertEqual(_archived_end(str(self.backups), "00000001000000000000000C.00000028.backup", 1, 16 * 2**20),
                         0x0C000000)
        self.assertEqual(_archived_end(str(self.backups), "00000002.history", 2, 16 * 2**20), 0x10000000)

    def test_without_the_disk_the_name_pg_stat_archiver_gives_when_it_is_a_segment_of_this_timeline(self):
        self.assertEqual(_archived_end(None, A, 1, 16 * 2**20), 0x0B000000)
        self.assertEqual(_archived_end(None, "0000000100000001000000FF", 1, 16 * 2**20), 2 << 32)
        self.assertIsNone(_archived_end(None, "00000001000000000000000A.00000028.backup", 1, 16 * 2**20))
        self.assertIsNone(_archived_end(str(self.backups), "00000002.history", 2, 16 * 2**20))
        self.assertIsNone(_archived_end(None, A, 2, 16 * 2**20))


class TheArchiveCheckAsksThisDatabaseTests(TestCase):
    @skipUnless(connection.vendor == "sqlite", "SQLite only")
    def test_on_sqlite_it_does_not_apply(self):
        with override_settings(WAL_ARCHIVE_REQUIRED=True):
            wal = archive()
            self.assertFalse(wal["applies"])
            self.assertEqual(wal["said"], "Does not apply: the database is SQLite, which keeps no WAL to archive.")
            self.assertEqual(_archive_failing(None), 0)
            self.assertEqual(server()["archive"]["problems"], [])
            self.assertIn(("WARN", "Restore to a moment", wal["said"]), checks())

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL only")
    def test_a_database_that_does_not_archive_reads_not_archiving_and_is_red_where_the_plant_archives(self):
        # The real view on the test database's own server, whose archive_mode is off: nothing ever archived.
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('archive_mode'), last_archived_time FROM pg_stat_archiver")
            mode, last = cursor.fetchone()
        if mode != "off":
            self.skipTest(f"this server archives (archive_mode {mode})")
        self.assertIsNone(last)
        red = "PostgreSQL is not archiving its WAL: archive_mode is off"
        with override_settings(WAL_ARCHIVE_REQUIRED=True, BACKUP_DIR=None):
            wal = archive()
            self.assertEqual((wal["ok"], wal["problems"], wal["said"]), (False, [red], "Not archiving."))
            self.assertIn(red, server()["problems"])
            self.assertEqual(_archive_failing(None), 1)
            self.assertIn(("FAIL", "Restore to a moment", red + "."), checks())
        # A plant that says it does not archive is not asked, and go_live_check refuses it.
        with override_settings(WAL_ARCHIVE_REQUIRED=False):
            self.assertFalse(archive()["configured"])
            self.assertNotIn(red, server()["problems"])
            self.assertEqual(_archive_failing(None), 0)
            refused = [found for found in checks() if found[1] == "Restore to a moment"]
            self.assertEqual(refused[0][0], "FAIL")
            self.assertIn("The database's WAL is not archived", refused[0][2])

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL only")
    def test_the_application_role_may_ask(self):
        # The application connects as erp_app, which owns nothing: everything the check calls is anyone's to call.
        with connection.cursor() as cursor:
            for function in ("pg_current_wal_lsn()", "pg_walfile_name(pg_lsn)", "pg_stat_get_archiver()",
                             "pg_control_checkpoint()", "pg_postmaster_start_time()"):
                cursor.execute("SELECT has_function_privilege('public', %s, 'EXECUTE')", [function])
                with self.subTest(function=function):
                    self.assertTrue(cursor.fetchone()[0])


class TheBaseBackupBesideTheArchiveTests(SimpleTestCase):
    def setUp(self):
        self.backups = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.backups, True)
        (self.backups / "offsite").mkdir()
        (self.backups / "media").mkdir()
        (self.backups / "media" / ".copied").write_text("1 2026-12-15T11:55:00+0530 0\n")

    def test_the_attachments_must_have_been_copied_beside_the_wal_in_the_last_half_hour(self):
        # O697: a restore to a moment puts the attachments back from that copy; one that stopped is red.
        self.base("erp_2026-12-15_0200", 4)
        copied = self.backups / "media" / ".copied"
        moment = time.time() - 40 * 60
        os.utime(copied, (moment, moment))
        self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0],
                         ["the attachments were last copied beside the WAL 40 minutes ago"])
        os.remove(copied)
        self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0],
                         ["the attachments have never been copied beside the WAL (docker compose run --rm backup media)"])
        (self.backups / "media" / ".copied").write_text("1 2026-12-15T11:55:00+0530 0\n")
        self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0], [])

    def base(self, name, hours_ago):
        folder = self.backups / "base" / name
        folder.mkdir(parents=True)
        (folder / "finished").write_text("1 x 000000010000000000000002\n")
        moment = time.time() - hours_ago * 3600
        os.utime(folder / "finished", (moment, moment))

    def test_without_a_base_backup_the_archive_replays_onto_nothing(self):
        (self.backups / "base").mkdir()
        (self.backups / "base" / "erp_2026-12-15_0200.partial").mkdir()
        self.assertEqual(_replay_problems(str(self.backups), timezone.now()),
                         (["no base backup for the archived WAL to replay onto (docker compose run --rm backup base)"], ""))

    def test_the_newest_base_backup_must_be_from_the_last_day(self):
        self.base("erp_2026-12-14_0200", 30)
        self.assertEqual(_replay_problems(str(self.backups), timezone.now()),
                         (["no base backup in the last day: the newest is erp_2026-12-14_0200"], "erp_2026-12-14_0200"))
        self.base("erp_2026-12-15_0200", 4)
        self.assertEqual(_replay_problems(str(self.backups), timezone.now()), ([], "erp_2026-12-15_0200"))

    def test_where_a_copy_leaves_the_plant_the_wal_must_have_left_in_the_last_half_hour(self):
        self.base("erp_2026-12-15_0200", 4)
        with override_settings(OFFSITE_REQUIRED=True):
            self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0],
                             ["the WAL archive has never left the plant (docker compose run --rm offsite wal)"])
            copied = self.backups / "offsite" / "last_wal_copy"
            copied.write_text(f"2026-12-15T11:20:00+0530 {A}\n")
            moment = time.time() - 40 * 60
            os.utime(copied, (moment, moment))
            self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0],
                             ["the WAL archive last left the plant 40 minutes ago"])
            os.utime(copied)
            self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0], [])
        with override_settings(OFFSITE_REQUIRED=False):
            os.remove(copied)
            self.assertEqual(_replay_problems(str(self.backups), timezone.now())[0], [])


class TheArchiveCommandTests(SimpleTestCase):
    """deploy/archive_wal.sh as PostgreSQL calls it: %p %f. Anything but 0 makes PostgreSQL keep and retry."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.wal, self.pg_wal = root / "wal", root / "pg_wal"
        self.wal.mkdir()
        self.pg_wal.mkdir()
        (self.pg_wal / A).write_bytes(b"segment A" * 1000)
        self.root = root

    def archive(self, name=A, where=None):
        return subprocess.run(["sh", str(DEPLOY / "archive_wal.sh"), str(self.pg_wal / name), name],
                              env=os.environ | {"WAL_ARCHIVE": str(where or self.wal)}, capture_output=True, text=True,
                              timeout=60)

    def test_a_segment_is_archived_whole_under_its_name_and_nothing_else_is_left(self):
        done = self.archive()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(os.listdir(self.wal)), [A])
        self.assertEqual((self.wal / A).read_bytes(), b"segment A" * 1000)

    def test_the_same_segment_asked_again_succeeds_and_other_bytes_never_overwrite_it(self):
        self.assertEqual(self.archive().returncode, 0)
        # PostgreSQL asks again after a crash between the copy and its own record of it: the same bytes are done.
        self.assertEqual(self.archive().returncode, 0)
        (self.pg_wal / A).write_bytes(b"another cluster's segment A")
        done = self.archive()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"{self.wal / A} already exists with other contents; not overwritten", done.stderr)
        self.assertEqual((self.wal / A).read_bytes(), b"segment A" * 1000)
        self.assertEqual(sorted(os.listdir(self.wal)), [A])

    def test_no_archive_directory_fails_so_postgresql_keeps_the_segment(self):
        done = self.archive(where=self.root / "not-mounted")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no archive directory at", done.stderr)

    def test_a_copy_that_fails_fails_and_leaves_no_half_written_file(self):
        done = self.archive(name=B)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(os.listdir(self.wal), [])


@skipUnless(shutil.which("pg_archivecleanup"), "no pg_archivecleanup on this machine")
class TheNightlyBaseBackupTests(SimpleTestCase):
    """deploy/backup.sh base, with pg_basebackup stubbed (a backup_label naming its first segment) and the real
    pg_archivecleanup: the newest BASE_KEEP stay, and the WAL the oldest of them needs."""

    STUB = ('for a; do case $a in --pgdata=*) d=${a#--pgdata=};; esac; done\n'
            '[ -n "${FAIL_BASE:-}" ] && { mkdir -p "$d"; exit 1; }\n'
            't=$(mktemp -d); mkdir -p -m 700 "$d"; mkdir "$t/w"\n'
            "printf 'START WAL LOCATION: 0/2C000028 (file 00000001000000000000002C)\\n' > \"$t/backup_label\"\n"
            'tar -czf "$d/base.tar.gz" -C "$t" backup_label && tar -czf "$d/pg_wal.tar.gz" -C "$t/w" .\n'
            'chmod 600 "$d"/*.tar.gz\n')
    WAL = ["000000010000000000000028", "000000010000000000000029", "00000001000000000000002A",
           "00000001000000000000002B", "00000001000000000000002C", "00000002.history"]

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.backups, tools = root / "backups", root / "bin"
        self.wal, self.bases = self.backups / "wal", self.backups / "base"
        for folder in (self.wal, self.bases, tools):
            folder.mkdir(parents=True)
        tool("pg_basebackup", self.STUB, tools)
        for name, start in (("erp_2026-12-12_0200", "28"), ("erp_2026-12-13_0200", "2A"), ("erp_2026-12-14_0200", "2B")):
            (self.bases / name).mkdir()
            (self.bases / name / "finished").write_text(f"1 x 0000000100000000000000{start}\n")
        for name in self.WAL:
            (self.wal / name).write_bytes(b"x")
        self.env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "BACKUP_DIR": str(self.backups),
                                 "DATABASE_URL": "x", "ERP_WAL_ARCHIVE": "yes", "BASE_KEEP": "3"}

    def backup(self, **env):
        return subprocess.run(["sh", str(DEPLOY / "backup.sh"), "base"], env=self.env | env, capture_output=True,
                              text=True, timeout=60)

    def test_the_oldest_base_backup_goes_with_the_wal_only_it_needed(self):
        done = self.backup()
        self.assertEqual(done.returncode, 0, done.stderr)
        kept = sorted(os.listdir(self.bases))
        self.assertEqual(kept[:2], ["erp_2026-12-13_0200", "erp_2026-12-14_0200"])
        self.assertEqual(len(kept), 3)
        self.assertEqual((self.bases / kept[2] / "finished").read_text().split()[2], "00000001000000000000002C")
        # The oldest kept starts at 2A: 28 and 29 go; 2A onward and the timeline's history stay.
        self.assertEqual(sorted(os.listdir(self.wal)), self.WAL[2:])
        # pg_basebackup keeps its folder to its own user (root in the backup container); the restore runs as postgres.
        newest = self.bases / kept[2]
        self.assertEqual(newest.stat().st_mode & 0o005, 0o005)
        for name in ("base.tar.gz", "pg_wal.tar.gz", "finished"):
            with self.subTest(name=name):
                self.assertEqual((newest / name).stat().st_mode & 0o004, 0o004)

    def test_a_base_backup_that_fails_keeps_every_older_one_and_all_the_wal(self):
        done = self.backup(FAIL_BASE="yes")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("BASE BACKUP FAILED: pg_basebackup exited 1; older base backups and their WAL kept", done.stderr)
        self.assertEqual(sorted(os.listdir(self.bases)),
                         ["erp_2026-12-12_0200", "erp_2026-12-13_0200", "erp_2026-12-14_0200"])
        self.assertEqual(sorted(os.listdir(self.wal)), self.WAL)


class TheRestoreRefusesTests(SimpleTestCase):
    """deploy/restore_to_time.sh's refusals, each asked before it touches anything (the drill proves the rest)."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.backups, self.pgdata, self.media = root / "backups", root / "pg", root / "media"
        for folder in (self.backups / "wal", self.backups / "base", self.backups / "media", self.media):
            folder.mkdir(parents=True)

    def restore(self, moment, *timeline, **env):
        return subprocess.run(["sh", str(DEPLOY / "restore_to_time.sh"), moment, *timeline], capture_output=True, text=True,
                              env=os.environ | {"BACKUP_DIR": str(self.backups), "PGDATA": str(self.pgdata),
                                                "PLANT_TZ": "Asia/Kolkata", "MEDIA_DIR": str(self.media)} | env,
                              timeout=60)

    # O697: the attachments come back with the database, or the operator says the database alone.
    def test_without_the_attachments_copy_or_a_volume_to_put_it_into_it_is_refused(self):
        shutil.rmtree(self.backups / "media")
        self.assertRefused(self.restore("2026-12-15 17:30"), "there is no copy of the attachments beside the backups")
        (self.backups / "media").mkdir()
        shutil.rmtree(self.media)
        self.assertRefused(self.restore("2026-12-15 17:30"),
                           f"there is no attachments volume at {self.media} to put them back into")
        self.assertRefused(self.restore("2026-12-15 17:30", RESTORE_MEDIA="maybe"), "RESTORE_MEDIA is yes or no")
        # The database alone: past the attachments to the next refusal.
        self.assertRefused(self.restore("2026-12-15 17:30", RESTORE_MEDIA="no"), "there is no base backup in")

    def assertRefused(self, done, words):
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn(words, done.stderr)
        self.assertIn("nothing changed", done.stderr)
        self.assertFalse(self.pgdata.exists())

    def test_a_moment_not_written_as_the_plant_writes_it_is_refused(self):
        self.assertRefused(self.restore("15/12/2026 17:30"),
                           "say the moment as \"YYYY-MM-DD HH:MM\" in plant time (Asia/Kolkata), or latest")
        self.assertRefused(self.restore("2026-02-30 10:00"), "2026-02-30 10:00 is not a day and a time on the clock")

    def test_without_a_base_backup_it_is_refused(self):
        self.assertRefused(self.restore("2026-12-15 17:30"), "there is no base backup in")

    def test_a_moment_before_the_oldest_base_backup_is_refused_saying_when_that_finished(self):
        # 02:01:00 on 14 December in the plant is 20:31:00 UTC on the 13th.
        finished = int(datetime.datetime(2026, 12, 13, 20, 31, tzinfo=datetime.timezone.utc).timestamp())
        self.base("erp_2026-12-14_0200", finished, 1, "0/AA000028")
        self.assertRefused(self.restore("2026-12-14 02:00"),
                           "2026-12-14 02:00 is before the oldest base backup, which finished at 2026-12-14 02:01:00")
        # After it, with no transaction archived, there is nothing to replay to.
        self.assertRefused(self.restore("2026-12-14 02:05"),
                           "holds no transaction on timeline 1 to replay to 2026-12-14 02:05")

    # O699: a restore can go back along the history another restore left, by its timeline's number.
    def base(self, name, finished, timeline, checkpoint):
        """A base backup as backup.sh leaves one: `finished`, and the backup_label it read back from base.tar.gz."""
        folder = self.backups / "base" / name
        folder.mkdir()
        (folder / "finished").write_text(f"{finished} x {timeline:08X}00000000000000AA\n")
        (folder / "backup_label").write_text(f"START WAL LOCATION: {checkpoint} (file {timeline:08X}00000000000000AA)\n"
                                             f"CHECKPOINT LOCATION: {checkpoint}\nSTART TIMELINE: {timeline}\n")

    def left(self):
        """Timeline 2, made by a restore to 03:00 on the 14th: it left timeline 1 at 0/5000000."""
        (self.backups / "wal" / "00000002.history").write_text("1\t0/5000000\tbefore 2026-12-14 03:00:00+05:30\n")

    def test_a_timeline_the_archive_does_not_hold_or_not_a_number_is_refused(self):
        self.assertRefused(self.restore("2026-12-14 02:05", "2"), "the archive holds no timeline 2: timeline 1")
        for said in ("two", "02", "0"):
            with self.subTest(said=said):
                self.assertRefused(self.restore("2026-12-14 02:05", said),
                                   f"say the timeline as its number (restore_to_time.sh timelines lists them), or "
                                   f"latest; not '{said}'")

    def test_timelines_lists_each_history_where_it_left_and_its_last_transaction(self):
        self.left()
        done = self.restore("timelines")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), [
            "timeline 1: the first; last transaction none archived",
            "timeline 2: from timeline 1 at 0/5000000 (before 2026-12-14 03:00:00+05:30); last transaction none archived"])

    def test_a_base_backup_off_the_timelines_history_is_refused_before_anything_is_emptied(self):
        self.left()
        # 04:00 on the 14th in the plant is 22:30 UTC on the 13th. Taken on timeline 2: not on timeline 1's history.
        finished = int(datetime.datetime(2026, 12, 13, 22, 30, tzinfo=datetime.timezone.utc).timestamp())
        self.base("erp_2026-12-14_0400", finished, 2, "0/5000100")
        self.assertRefused(self.restore("2026-12-14 05:00", "1"),
                           "no base backup finished before 2026-12-14 05:00 lies on timeline 1's history")
        # Taken on timeline 1 after timeline 2 left it (0/6000028 is past 0/5000000): not on timeline 2's history.
        shutil.rmtree(self.backups / "base" / "erp_2026-12-14_0400")
        self.base("erp_2026-12-14_0400", finished, 1, "0/6000028")
        self.assertRefused(self.restore("2026-12-14 05:00", "2"),
                           "no base backup finished before 2026-12-14 05:00 lies on timeline 2's history")
        self.assertRefused(self.restore("2026-12-14 05:00"),
                           "no base backup finished before 2026-12-14 05:00 lies on timeline 2's history")
        # Along timeline 1 it is on the history, and the refusal is the next one: nothing archived to replay.
        self.assertRefused(self.restore("2026-12-14 05:00", "1"),
                           "holds no transaction on timeline 1 to replay to 2026-12-14 05:00")


class TheWalLeavesThePlantTests(SimpleTestCase):
    """deploy/offsite.sh wal, over a plain directory standing for the far side."""

    FAKE = ('case "$1" in\n'
            '  copy) [ -n "${FAKE_RCLONE_DROPS:-}" ] && exit 0; mkdir -p "$3"\n'
            '        for f in "$2"/*; do [ -e "$f" ] && cp -r "$f" "$3"/; done; exit 0 ;;\n'
            '  lsf) ls "$2" | grep -Fx -- "$4" || true ;;\n'
            'esac\n')

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.backups, self.far, tools = root / "backups", root / "far", root / "bin"
        for place in (self.backups / "wal", self.backups / "base" / "erp_2026-12-15_0200", self.far, tools):
            place.mkdir(parents=True)
        tool("rclone", self.FAKE, tools)
        for name in (A, B, f".{B}.123"):
            (self.backups / "wal" / name).write_bytes(b"x")
        (self.backups / "base" / "erp_2026-12-15_0200" / "finished").write_text("1 x A\n")
        self.env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "BACKUP_DIR": str(self.backups),
                                 "OFFSITE_REMOTE": str(self.far)}

    def ship(self, **env):
        return subprocess.run(["sh", str(DEPLOY / "offsite.sh"), "wal"], capture_output=True, text=True,
                              env=self.env | env, timeout=60)

    def test_the_archive_and_the_base_backups_are_copied_looked_for_and_recorded(self):
        done = self.ship()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(os.listdir(self.far / "wal")), [A, B])
        self.assertTrue((self.far / "base" / "erp_2026-12-15_0200" / "finished").exists())
        said = (self.backups / "offsite" / "last_wal_copy").read_text().split()
        self.assertEqual(said[1], B)
        datetime.datetime.strptime(said[0], "%Y-%m-%dT%H:%M:%S%z")

    def test_a_segment_that_did_not_arrive_is_said_and_not_recorded(self):
        done = self.ship(FAKE_RCLONE_DROPS="yes")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"{B} is not on the far side after the copy", done.stderr)
        self.assertFalse((self.backups / "offsite" / "last_wal_copy").exists())
        self.assertIn("not on the far side", (self.backups / "offsite" / "last_wal_failure").read_text())

    def test_the_attachments_beside_the_wal_go_with_it(self):
        (self.backups / "media" / "2026").mkdir(parents=True)
        (self.backups / "media" / "2026" / "scan.pdf").write_bytes(b"scan")
        (self.backups / "media" / ".copied").write_text("1 x 1\n")
        # O706: the versions a restore to an earlier moment puts back go too.
        (self.backups / "media_versions" / "1765950000_2026-12-17T054000Z" / "2026").mkdir(parents=True)
        (self.backups / "media_versions" / "1765950000_2026-12-17T054000Z" / "2026" / "scan.pdf").write_bytes(b"old")
        done = self.ship()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.far / "media" / "2026" / "scan.pdf").read_bytes(), b"scan")
        self.assertEqual((self.far / "media_versions" / "1765950000_2026-12-17T054000Z" / "2026" / "scan.pdf").read_bytes(),
                         b"old")

    def test_a_plant_that_archives_nothing_ships_nothing(self):
        shutil.rmtree(self.backups / "wal")
        done = self.ship()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.backups / "offsite").exists())


class TheAttachmentsBesideTheWalTests(SimpleTestCase):
    """O697: deploy/backup.sh media (every MEDIA_EVERY seconds between nights) copies the media volume beside the WAL
    with deploy/media_copy.sh, which restore_to_time.sh runs the other way. New and newer files only, never a
    deletion, never a half-written file under a real name."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.backups, self.media = root / "backups", root / "media"
        (self.media / "2026" / "12").mkdir(parents=True)
        self.backups.mkdir()
        self.copy_dir = self.backups / "media"
        self.env = os.environ | {"BACKUP_DIR": str(self.backups), "MEDIA_DIR": str(self.media), "ERP_WAL_ARCHIVE": "yes"}

    def attach(self, name, body, minutes_ago=0):
        path = self.media / "2026" / "12" / name
        path.write_bytes(body)
        moment = time.time() - minutes_ago * 60
        os.utime(path, (moment, moment))

    def copy(self):
        return subprocess.run(["sh", str(DEPLOY / "backup.sh"), "media"], env=self.env, capture_output=True,
                              text=True, timeout=60)

    def held(self):
        return {str(path.relative_to(self.copy_dir)): path.read_bytes() for path in sorted(self.copy_dir.rglob("*"))
                if path.is_file()}

    def test_new_files_are_copied_once_and_the_copy_recorded(self):
        self.attach("scan_1.pdf", b"one", minutes_ago=10)
        self.attach("scan_2.pdf", b"two")
        done = self.copy()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.held(), {".copied": (self.copy_dir / ".copied").read_bytes(), ".gone": b"",
                                       "2026/12/scan_1.pdf": b"one", "2026/12/scan_2.pdf": b"two"})
        recorded = (self.copy_dir / ".copied").read_text().split()
        self.assertEqual(recorded[2], "2")
        datetime.datetime.strptime(recorded[1], "%Y-%m-%dT%H:%M:%S%z")
        self.assertIn("attachments copied beside the WAL: 2", done.stdout)
        # Asked again, nothing is new.
        self.assertEqual(self.copy().returncode, 0)
        self.assertEqual((self.copy_dir / ".copied").read_text().split()[2], "0")

    def test_a_newer_file_is_copied_again_and_one_gone_from_the_volume_stays_in_the_copy(self):
        self.attach("scan_1.pdf", b"one", minutes_ago=10)
        self.attach("scan_2.pdf", b"two", minutes_ago=10)
        self.assertEqual(self.copy().returncode, 0)
        self.attach("scan_1.pdf", b"one, rescanned")
        (self.media / "2026" / "12" / "scan_2.pdf").unlink()
        before = int(time.time())
        self.assertEqual(self.copy().returncode, 0)
        held = self.held()
        self.assertEqual((held["2026/12/scan_1.pdf"], held["2026/12/scan_2.pdf"]), (b"one, rescanned", b"two"))
        # O706: the bytes the rescan replaced are kept under the copy's own time; O705: when scan_2 was seen gone.
        (folder,) = os.listdir(self.backups / "media_versions")
        self.assertGreaterEqual(int(folder.split("_")[0]), before)
        self.assertEqual((self.backups / "media_versions" / folder / "2026" / "12" / "scan_1.pdf").read_bytes(), b"one")
        seen, gone = held[".gone"].decode().split()
        self.assertEqual((int(seen) >= before, gone), (True, "2026/12/scan_2.pdf"))
        # Seen again later, it keeps the first time; back on the volume, it leaves the record.
        self.assertEqual(self.copy().returncode, 0)
        self.assertEqual(self.held()[".gone"], held[".gone"])
        self.attach("scan_2.pdf", b"two")
        self.assertEqual(self.copy().returncode, 0)
        self.assertEqual(self.held()[".gone"], b"")

    def test_a_copy_cut_short_bears_no_files_name_and_is_never_copied_back(self):
        self.attach("scan_1.pdf", b"one")
        # What a power cut mid-copy leaves: the dot-name only. The real name is absent, so it is copied next time.
        (self.copy_dir / "2026" / "12").mkdir(parents=True)
        (self.copy_dir / "2026" / "12" / ".scan_1.pdf.part").write_bytes(b"o")
        self.assertEqual(self.copy().returncode, 0)
        self.assertEqual((self.copy_dir / "2026" / "12" / "scan_1.pdf").read_bytes(), b"one")
        # The other way, as a restore runs it: the volume gets the file, not the dot-names.
        volume = self.backups.parent / "restored"
        done = subprocess.run(["sh", str(DEPLOY / "media_copy.sh"), "restore", str(self.copy_dir),
                               str(self.backups / "media_versions"), str(volume), "latest"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, "1\n"), done.stderr)
        self.assertEqual(sorted(str(path.relative_to(volume)) for path in volume.rglob("*") if path.is_file()),
                         ["2026/12/scan_1.pdf"])

    def test_between_nights_the_service_copies_them_every_media_every_seconds(self):
        # The service's loop, with sleep stubbed: it records each nap and stops the loop at the second.
        tools, naps = self.backups.parent / "bin", self.backups.parent / "naps"
        tools.mkdir()
        tool("sleep", 'echo "$1" >> "$NAPS"; [ "$(wc -l < "$NAPS")" -ge 2 ] && kill -9 $PPID; exit 0\n', tools)
        self.attach("scan_1.pdf", b"one")
        subprocess.run(["sh", str(DEPLOY / "backup.sh")], capture_output=True, text=True, timeout=60,
                       env=self.env | {"PATH": f"{tools}:{os.environ['PATH']}", "NAPS": str(naps), "MEDIA_EVERY": "300"})
        taken = [int(nap) for nap in naps.read_text().split()]
        self.assertEqual(len(taken), 2)
        self.assertTrue(all(0 < nap <= 300 for nap in taken), taken)
        self.assertEqual((self.copy_dir / "2026" / "12" / "scan_1.pdf").read_bytes(), b"one")

    def test_no_media_volume_fails_and_says_so(self):
        shutil.rmtree(self.media)
        done = self.copy()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"media_copy: no directory at {self.media}", done.stderr)
        self.assertIn("ATTACHMENTS COPY FAILED", done.stderr)
        self.assertFalse((self.copy_dir / ".copied").exists())


class TheVersionsAndTheWindowTests(SimpleTestCase):
    """
    O706: a file rewritten in place under the same name comes back from a restore as it stood at the moment: the copy
    keeps the bytes it replaces under its own time, and the restore takes the oldest version replaced after the
    moment, else the current copy. O705: the night's pruning drops a version replaced, or a file first seen gone,
    before the oldest kept base backup finished, and nothing a restore since then can want. Worked in
    calc_dep2/o706_o705_rules.py; the copy's clock is stubbed (FAKE_NOW) to put each copy at its minute.
    """

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.live, self.backups, tools = root / "media", root / "backups", root / "bin"
        for folder in (self.live / "2026" / "12", self.backups, tools):
            folder.mkdir(parents=True)
        self.copy_dir, self.versions = self.backups / "media", self.backups / "media_versions"
        tool("date", f'[ -n "${{FAKE_NOW:-}}" ] && [ "$*" = "+%s" ] && {{ echo "$FAKE_NOW"; exit 0; }}\n'
                     f'exec {shutil.which("date")} "$@"\n', tools)
        self.env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"}

    @staticmethod
    def at(day, hhmm):
        return int(datetime.datetime(2026, 12, day, *map(int, hhmm.split(":")), tzinfo=PLANT).timestamp())

    def write(self, name, body, day, hhmm):
        path = self.live / "2026" / "12" / name
        path.write_bytes(body)
        os.utime(path, (self.at(day, hhmm), self.at(day, hhmm)))

    def media(self, *args, now=None):
        done = subprocess.run(["sh", str(DEPLOY / "media_copy.sh"), *map(str, args)], capture_output=True, text=True,
                              timeout=60, env=self.env | ({"FAKE_NOW": str(now)} if now else {}))
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def keep(self, day, hhmm):
        return self.media("keep", self.live, self.copy_dir, self.versions, now=self.at(day, hhmm))

    def restored(self, day, hhmm, name="note.pdf"):
        volume = self.live.parent / f"restored_{day}_{hhmm.replace(':', '')}"
        self.media("restore", self.copy_dir, self.versions, volume, self.at(day, hhmm) if day else "latest")
        path = volume / "2026" / "12" / name
        return path.read_bytes() if path.exists() else None

    def test_a_file_rewritten_at_ten_and_eleven_comes_back_as_it_stood_at_each_moment(self):
        # Written 09:00, rewritten 10:00 and 11:00; the copies that saw each at 09:02, 10:02 and 11:02.
        self.write("note.pdf", b"v1", 17, "09:00")
        self.assertEqual(self.keep(17, "09:02"), "1")
        self.assertEqual(self.keep(17, "09:07"), "0")
        self.write("note.pdf", b"v2", 17, "10:00")
        self.keep(17, "10:02")
        self.write("note.pdf", b"v3", 17, "11:00")
        self.keep(17, "11:02")
        self.assertEqual(sorted(os.listdir(self.versions)), [f"{self.at(17, '10:02')}_2026-12-17T043200Z",
                                                             f"{self.at(17, '11:02')}_2026-12-17T053200Z"])
        self.assertEqual([self.restored(17, moment) for moment in ("09:30", "10:30", "11:30")], [b"v1", b"v2", b"v3"])
        self.assertEqual(self.restored(None, "latest"), b"v3")

    def test_a_restore_keeps_what_the_volume_held_and_the_copy_records_what_it_put_back(self):
        self.write("note.pdf", b"v1", 17, "09:00")
        self.keep(17, "09:02")
        self.write("note.pdf", b"v2", 17, "10:00")
        self.keep(17, "10:02")
        # v3 written at 11:58, not yet copied, when the plant restores to 09:30 at 12:00 (restore_to_time.sh's three
        # steps): the volume copied in, the moment put back, the volume copied in again.
        self.write("note.pdf", b"v3", 17, "11:58")
        self.keep(17, "12:00")
        self.media("restore", self.copy_dir, self.versions, self.live, self.at(17, "09:30"))
        self.keep(17, "12:01")
        self.assertEqual((self.live / "2026" / "12" / "note.pdf").read_bytes(), b"v1")
        # Restored again: to 12:00:30, v3 (it stood until the restore); to 11:00, v2; to the end, v1.
        volume = self.live.parent / "again"
        self.media("restore", self.copy_dir, self.versions, volume, self.at(17, "12:00") + 30)
        self.assertEqual((volume / "2026" / "12" / "note.pdf").read_bytes(), b"v3")
        self.assertEqual([self.restored(17, "11:00"), self.restored(None, "latest")], [b"v2", b"v1"])

    def test_the_night_prunes_what_no_restore_in_the_window_wants_and_keeps_what_one_does(self):
        # Base backups finished 12, 13 and 14 December at 02:00; tonight's makes four and BASE_KEEP=3 retires the
        # 12th, so the window opens at 13 December 02:00.
        bases = self.backups / "base"
        for day in (12, 13, 14):
            (bases / f"erp_2026-12-{day}_0200").mkdir(parents=True)
            (bases / f"erp_2026-12-{day}_0200" / "finished").write_text(f"{self.at(day, '02:00')} x 000000010000000000000001\n")
        (self.backups / "wal").mkdir()
        tool("pg_basebackup", TheNightlyBaseBackupTests.STUB, self.live.parent / "bin")
        tool("pg_archivecleanup", "exit 0\n", self.live.parent / "bin")
        for name in ("old.pdf", "recent.pdf", "gone_long_ago.pdf", "gone_yesterday.pdf", "back.pdf"):
            self.write(name, name.encode(), 11, "09:00")
        self.keep(11, "09:02")
        self.write("old.pdf", b"old, rewritten", 12, "10:00")
        (self.live / "2026" / "12" / "gone_long_ago.pdf").unlink()
        (self.live / "2026" / "12" / "back.pdf").unlink()
        self.keep(12, "10:02")
        self.write("back.pdf", b"back.pdf", 11, "09:00")
        self.write("recent.pdf", b"recent, rewritten", 16, "10:00")
        (self.live / "2026" / "12" / "gone_yesterday.pdf").unlink()
        self.keep(16, "15:02")
        done = subprocess.run(["sh", str(DEPLOY / "backup.sh"), "base"], capture_output=True, text=True, timeout=60,
                              env=self.env | {"BACKUP_DIR": str(self.backups), "DATABASE_URL": "x", "BASE_KEEP": "3",
                                              "ERP_WAL_ARCHIVE": "yes", "MEDIA_DIR": str(self.live)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("attachments pruned beside the WAL: 2 files from before erp_2026-12-13_0200", done.stdout)
        # The 12th's folder (old.pdf's first bytes) and gone_long_ago.pdf went; back.pdf came back, so it stays.
        self.assertEqual(os.listdir(self.versions), [f"{self.at(16, '15:02')}_2026-12-16T093200Z"])
        self.assertEqual(sorted(os.listdir(self.copy_dir / "2026" / "12")),
                         ["back.pdf", "gone_yesterday.pdf", "old.pdf", "recent.pdf"])
        self.assertEqual((self.copy_dir / ".gone").read_text(), f"{self.at(16, '15:02')} 2026/12/gone_yesterday.pdf\n")
        # The file deleted yesterday comes back from a restore to the day before yesterday, with recent.pdf's bytes then.
        self.assertEqual(self.restored(15, "12:00", "gone_yesterday.pdf"), b"gone_yesterday.pdf")
        self.assertEqual(self.restored(15, "12:01", "recent.pdf"), b"recent.pdf")

    def test_a_volume_with_no_file_while_the_copy_holds_some_is_refused_and_nothing_recorded_gone(self):
        self.write("note.pdf", b"v1", 17, "09:00")
        self.keep(17, "09:02")
        (self.live / "2026" / "12" / "note.pdf").unlink()
        done = subprocess.run(["sh", str(DEPLOY / "media_copy.sh"), "keep", str(self.live), str(self.copy_dir),
                               str(self.versions)], capture_output=True, text=True, timeout=60, env=self.env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is the volume mounted? nothing copied or recorded as gone", done.stderr)
        self.assertEqual((self.copy_dir / ".gone").read_text(), "")
