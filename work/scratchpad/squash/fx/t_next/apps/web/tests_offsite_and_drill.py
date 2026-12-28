"""
The backups' two proofs (the review panel's architect and security seats, g102): that last night's left the plant,
and that a backup was restored and found whole within the month. deploy/offsite.sh and deploy/restore_drill.sh
write a line beside the backups; the Health screen, the morning checks and go_live_check read it. Before this the
copy off the premises was a root cron line nobody looked at, and the restore was a hope.
"""

import datetime
import os
import shutil
import stat
import subprocess
import tempfile
import time
from io import StringIO
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from .checks import _drill_due, _offsite_stale
from .health import drill, offsite, server

DEPLOY = Path(settings.BASE_DIR) / "deploy"
SERVER = os.environ.get("BACKUP_TEST_SERVER", "postgres://erp:erp@localhost:5432/postgres")
TOOLS = all(shutil.which(tool) for tool in ("pg_dump", "pg_restore", "psql", "tar"))


def aged(path, hours):
    """The file written `hours` ago."""
    moment = time.time() - hours * 3600
    os.utime(path, (moment, moment))


class TheChecksReadWhatTheBackupSideWroteTests(TestCase):
    def setUp(self):
        self.backups = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.backups, True)
        (self.backups / "offsite").mkdir()
        (self.backups / "drills").mkdir()
        # Last night's backup, so the backup check itself has nothing to say.
        (self.backups / "erp_2026-12-15_0200.dump").write_bytes(b"x")

    def test_a_plant_that_sends_no_copy_is_not_asked_and_go_live_check_fails_it(self):
        with override_settings(BACKUP_DIR=str(self.backups), OFFSITE_REQUIRED=False):
            self.assertEqual(offsite()["configured"], False)
            self.assertEqual(_offsite_stale(None), 0)
            out = StringIO()
            with self.assertRaises(CommandError):
                call_command("go_live_check", stdout=out)
        self.assertIn("FAIL  Off-site copy", out.getvalue())

    def test_no_copy_recorded_or_one_older_than_thirty_hours_is_a_problem(self):
        with override_settings(BACKUP_DIR=str(self.backups), OFFSITE_REQUIRED=True):
            self.assertIn("no off-site copy found", server()["problems"])
            self.assertEqual(_offsite_stale(None), 1)
            stamp = self.backups / "offsite" / "last_copy"
            stamp.write_text("2026-12-15T03:30:02+0530 erp_2026-12-15_0200.dump\n")
            fresh = offsite()
            self.assertEqual((fresh["stale"], fresh["said"]),
                             (False, "2026-12-15T03:30:02+0530 erp_2026-12-15_0200.dump"))
            self.assertNotIn("no off-site copy in the last day", server()["problems"])
            aged(stamp, 31)
            self.assertTrue(offsite()["stale"])
            self.assertIn("no off-site copy in the last day", server()["problems"])
            self.assertEqual(_offsite_stale(None), 1)

    def test_a_drill_older_than_35_days_is_due_and_the_server_is_not_broken_for_it(self):
        with override_settings(BACKUP_DIR=str(self.backups), OFFSITE_REQUIRED=False):
            self.assertTrue(drill()["stale"])
            self.assertEqual(_drill_due(None), 1)
            record = self.backups / "drills" / "last_drill"
            record.write_text("2026-12-01T10:00:00+0530 erp_2026-12-01_0200.dump restored in 41s\n")
            self.assertEqual((drill()["stale"], _drill_due(None)), (False, 0))
            aged(record, 36 * 24)
            self.assertEqual((drill()["stale"], _drill_due(None)), (True, 1))
            # Listed in the morning checks; the server is not unwell for it (its other problems are this run's).
            self.assertFalse([said for said in server()["problems"] if "drill" in said or "restore" in said])


FAKE_RCLONE = """#!/bin/sh
# rclone as offsite.sh calls it, over a plain directory: copy SRC DST ... and lsf DST --include NAME.
case "$1" in
    copy) [ -n "${FAKE_RCLONE_DROPS:-}" ] && exit 0
          for file in "$2"/erp_*; do cp "$file" "$3"/; done ;;
    lsf) ls "$2" | grep -Fx -- "$4" || true ;;
esac
"""


class TheOffsiteScriptTests(SimpleTestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.backups, self.far, tools = root / "backups", root / "far", root / "bin"
        for place in (self.backups, self.far, tools):
            place.mkdir()
        rclone = tools / "rclone"
        rclone.write_text(FAKE_RCLONE)
        rclone.chmod(rclone.stat().st_mode | stat.S_IEXEC)
        for name in ("erp_2026-12-14_0200.dump", "erp_2026-12-15_0200.dump", "erp_2026-12-15_0200.media.tar.gz"):
            (self.backups / name).write_bytes(b"x")
        self.env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "BACKUP_DIR": str(self.backups),
                                 "OFFSITE_REMOTE": str(self.far)}

    def copy(self, **env):
        return subprocess.run(["sh", str(DEPLOY / "offsite.sh"), "now"], capture_output=True, text=True,
                              env=self.env | env)

    def test_a_copy_that_did_not_arrive_is_said_and_not_recorded(self):
        done = self.copy(FAKE_RCLONE_DROPS="yes")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("erp_2026-12-15_0200.dump is not on the far side", done.stderr)
        self.assertFalse((self.backups / "offsite" / "last_copy").exists())
        self.assertIn("not on the far side", (self.backups / "offsite" / "last_failure").read_text())

    def test_the_newest_is_copied_looked_for_and_recorded(self):
        done = self.copy()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.far / "erp_2026-12-15_0200.media.tar.gz").exists())
        said = (self.backups / "offsite" / "last_copy").read_text().split()
        self.assertEqual(said[1], "erp_2026-12-15_0200.dump")
        datetime.datetime.strptime(said[0], "%Y-%m-%dT%H:%M:%S%z")
        self.assertFalse((self.backups / "offsite" / "last_failure").exists())


@skipUnless(TOOLS, "no PostgreSQL client tools on this machine")
class TheRestoreDrillTests(SimpleTestCase):
    def psql(self, url, sql):
        return subprocess.run(["psql", "--no-psqlrc", "-tA", "-v", "ON_ERROR_STOP=1", url, "-c", sql],
                              capture_output=True, text=True, check=True).stdout.strip()

    def setUp(self):
        # Not erp_drill_*: that is the drill's own scratch database, which the tests look for left behind.
        self.name = f"erp_backup_drilled_{os.getpid()}"
        try:
            self.psql(SERVER, f"DROP DATABASE IF EXISTS {self.name}")
            self.psql(SERVER, f"CREATE DATABASE {self.name}")
        except (subprocess.CalledProcessError, OSError) as failure:
            self.skipTest(f"no PostgreSQL server at {SERVER}: {failure}")
        self.addCleanup(self.psql, SERVER, f"DROP DATABASE IF EXISTS {self.name}")
        self.url = SERVER.rsplit("/", 1)[0] + "/" + self.name
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.backups, self.media = root / "backups", root / "media"
        self.backups.mkdir()
        scan = self.media / "attachments" / "lr-4471.pdf"
        scan.parent.mkdir(parents=True)
        scan.write_bytes(b"%PDF-1.4 LR 4471")
        self.psql(self.url, "CREATE TABLE accounting_journalentry (id int); INSERT INTO accounting_journalentry "
                            "VALUES (1), (2), (3); CREATE TABLE core_attachment (id int); "
                            "INSERT INTO core_attachment VALUES (1)")
        # The drill's scratch database, named for this test alone: asked after by name, not by any drill's prefix,
        # so another lane's drill on the same server, or a scratch an interrupted run left, decides nothing (g109).
        self.scratch = f"erp_drill_test_{os.getpid()}_{id(self)}"
        self.env = os.environ | {"ERP_DRILL_SCRATCH": self.scratch, "DATABASE_URL": self.url,
                                 "BACKUP_DIR": str(self.backups), "MEDIA_DIR": str(self.media)}
        taken = subprocess.run(["sh", str(DEPLOY / "backup.sh"), "now"], capture_output=True, text=True, env=self.env)
        self.assertEqual(taken.returncode, 0, taken.stderr)

    def drill(self):
        return subprocess.run(["sh", str(DEPLOY / "restore_drill.sh")], capture_output=True, text=True, env=self.env)

    def scratch_left(self):
        """Whether this test's drill left its scratch database on the server."""
        return self.psql(SERVER, f"SELECT count(*) FROM pg_database WHERE datname = '{self.scratch}'") != "0"

    def test_an_archive_that_does_not_match_its_manifest_fails_the_drill(self):
        (manifest,) = self.backups.glob("erp_*.media.sha256")
        manifest.write_text(manifest.read_text().replace("./attachments/lr-4471.pdf", "./attachments/other.pdf"))
        done = self.drill()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("does not match its manifest", done.stderr)
        self.assertFalse((self.backups / "drills" / "last_drill").exists())
        self.assertTrue((self.backups / "drills" / "last_failure").exists())
        self.assertFalse(self.scratch_left())

    def test_a_manifest_listing_a_file_the_archive_lacks_fails_the_drill(self):
        (manifest,) = self.backups.glob("erp_*.media.sha256")
        manifest.write_text(manifest.read_text() + f"{'0' * 64}  ./attachments/lost-in-the-copy.pdf\n")
        done = self.drill()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("the archive holds 1 files and the manifest lists 2", done.stderr)
        self.assertFalse((self.backups / "drills" / "last_drill").exists())

    def test_a_backup_whose_books_do_not_read_fails_and_leaves_no_scratch_database(self):
        # Taken from a database with no journal at all: restored, its count cannot be asked.
        self.psql(self.url, "DROP TABLE accounting_journalentry")
        for old in self.backups.iterdir():
            old.unlink()
        taken = subprocess.run(["sh", str(DEPLOY / "backup.sh"), "now"], capture_output=True, text=True, env=self.env)
        self.assertEqual(taken.returncode, 0, taken.stderr)
        done = self.drill()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("the restored books do not read", done.stderr)
        self.assertFalse(self.scratch_left())

    def test_the_newest_backup_restores_beside_the_books_and_is_recorded(self):
        done = self.drill()
        self.assertEqual(done.returncode, 0, done.stderr)
        said = (self.backups / "drills" / "last_drill").read_text()
        self.assertIn("3 journal entries, 1 attachments on record, 1 files matched", said)
        # The live database untouched, and no scratch database left behind.
        self.assertEqual(self.psql(self.url, "SELECT count(*) FROM accounting_journalentry"), "3")
        self.assertFalse(self.scratch_left())
