"""
docker-compose.yml read as compose reads it (O690). g97 wrote a value whose message held ": " unquoted, and the
whole file became unreadable: `docker compose up` would have refused to start anything, and no test read the file.
"""

import os
import re
from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

COMPOSE = Path(settings.BASE_DIR) / "docker-compose.yml"


class TheComposeFileReadsTests(SimpleTestCase):
    def setUp(self):
        self.compose = yaml.safe_load(COMPOSE.read_text())

    def test_it_reads_and_runs_the_plants_services(self):
        self.assertEqual(sorted(self.compose["services"]), ["backup", "db", "offsite", "proxy", "scheduler", "web"])
        # The off-site copy starts only when asked for: a plant with no rclone remote set up runs without it.
        self.assertEqual(self.compose["services"]["offsite"]["profiles"], ["offsite"])

    def test_every_setting_it_demands_says_so_whole(self):
        # A value read as a mapping, a list or a number is a value compose would not pass on as the text written.
        for name, service in self.compose["services"].items():
            for key, value in (service.get("environment") or {}).items():
                with self.subTest(service=name, setting=key):
                    self.assertIsInstance(value, str)

    def test_the_backups_follow_one_place_for_every_service_that_reads_them(self):
        # A second disk named once in .env (BACKUP_HOST_DIR) moves the backups for all three, or none.
        for name in ("web", "backup", "offsite", "scheduler", "db"):
            mounts = [volume for volume in self.compose["services"][name]["volumes"] if ":/backups" in volume]
            with self.subTest(service=name):
                self.assertEqual([mount.split(":/backups")[0] for mount in mounts], ["${BACKUP_HOST_DIR:-./backups}"])


class UnderLoadTests(SimpleTestCase):
    """What the server is given to stay answering under the plant's load (g111, RUNBOOK.md "Load")."""

    def setUp(self):
        self.compose = yaml.safe_load(COMPOSE.read_text())

    def test_the_database_logs_its_lock_waits_and_slow_statements(self):
        command = self.compose["services"]["db"]["command"]
        settings_given = dict(command[i + 1].split("=", 1) for i, word in enumerate(command) if word == "-c")
        self.assertEqual(settings_given["log_lock_waits"], "on")
        self.assertEqual(settings_given["log_min_duration_statement"], "2000")
        self.assertEqual(settings_given["shared_preload_libraries"], "pg_stat_statements")
        # The restore's one transaction still has room for every table's lock.
        self.assertEqual(settings_given["max_locks_per_transaction"], "1024")

    def test_the_application_waits_ten_seconds_on_a_held_row_and_answers_nine_at_once(self):
        environment = self.compose["services"]["web"]["environment"]
        self.assertEqual(environment["DATABASE_LOCK_TIMEOUT"], "${DATABASE_LOCK_TIMEOUT:-10s}")
        self.assertEqual(environment["WEB_CONCURRENCY"], "${WEB_CONCURRENCY:-9}")

    def test_the_image_takes_its_workers_from_the_setting(self):
        dockerfile = (Path(settings.BASE_DIR) / "Dockerfile").read_text()
        start = dockerfile[dockerfile.index("CMD ["):]
        # gunicorn reads WEB_CONCURRENCY only when no --workers is given; three when nothing sets it.
        self.assertNotIn("--workers", start)
        self.assertIn("ENV WEB_CONCURRENCY=3\n", dockerfile)


class TheSchedulerTests(SimpleTestCase):
    """The timed jobs run in a container of their own, with the application's settings (g112)."""

    def setUp(self):
        self.services = yaml.safe_load(COMPOSE.read_text())["services"]

    def test_it_runs_the_schedule_with_the_web_processes_settings(self):
        scheduler = self.services["scheduler"]
        self.assertEqual(scheduler["command"], ["python", "manage.py", "run_schedule"])
        self.assertEqual(scheduler["environment"], self.services["web"]["environment"])
        self.assertEqual(scheduler["restart"], "unless-stopped")
        # Not a profile: it starts with everything else.
        self.assertNotIn("profiles", scheduler)

    def test_the_health_checks_ask_after_it(self):
        self.assertEqual(self.services["web"]["environment"]["ERP_SCHEDULER"], "yes")



class TheDatabaseArchivesItsWalTests(SimpleTestCase):
    """Point-in-time recovery (g119, RUNBOOK.md "Restoring to a moment"): the db service archives every segment."""

    def setUp(self):
        self.services = yaml.safe_load(COMPOSE.read_text())["services"]

    def test_every_segment_goes_to_the_backups_disk_at_least_every_five_minutes(self):
        db = self.services["db"]
        command = db["command"]
        given = dict(command[at + 1].split("=", 1) for at, word in enumerate(command) if word == "-c")
        self.assertEqual(given["archive_mode"], "on")
        self.assertEqual(given["wal_level"], "replica")
        self.assertEqual(given["archive_command"], "/deploy/archive_wal.sh %p %f")
        self.assertLessEqual(int(given["archive_timeout"]), 300)
        self.assertEqual(given["hba_file"], "/deploy/pg_hba.conf")
        self.assertEqual(db["entrypoint"], ["/deploy/db_start.sh"])
        self.assertEqual(db["environment"]["WAL_ARCHIVE"], "/backups/wal")
        self.assertIn("./deploy:/deploy:ro", db["volumes"])
        # O697: restore_to_time.sh puts the attachments back into the media volume after the database.
        self.assertIn("media:/media", db["volumes"])
        for script in ("archive_wal.sh", "db_start.sh", "restore_to_time.sh", "pitr_drill.sh", "media_copy.sh"):
            with self.subTest(script=script):
                self.assertTrue(os.access(Path(settings.BASE_DIR) / "deploy" / script, os.X_OK))

    def test_the_base_backup_may_connect_for_replication_and_the_rest_as_the_image_allows(self):
        lines = [line.split() for line in (Path(settings.BASE_DIR) / "deploy" / "pg_hba.conf").read_text().splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
        self.assertIn(["host", "replication", "erp", "all", "scram-sha-256"], lines)
        # The image's own lines (docker-entrypoint.sh after initdb), kept as they were.
        self.assertEqual(lines[-1], ["host", "all", "all", "all", "scram-sha-256"])
        self.assertIn(["local", "all", "all", "trust"], lines)

    def test_the_application_the_backup_and_the_copy_know_it(self):
        self.assertEqual(self.services["web"]["environment"]["ERP_WAL_ARCHIVE"], "yes")
        self.assertEqual(self.services["backup"]["environment"]["ERP_WAL_ARCHIVE"], "yes")
        self.assertEqual(self.services["backup"]["environment"]["BASE_KEEP"], "${BASE_KEEP:-7}")
        self.assertEqual(self.services["offsite"]["environment"]["OFFSITE_WAL_EVERY"], "${OFFSITE_WAL_EVERY:-300}")


class TheChannelsSettingsReachTheServerTests(SimpleTestCase):
    """
    O936: config/settings.py reads WhatsApp's keys and apps/gst/gsp.py the GSP's, but docker-compose.yml passed
    neither into the container, and .env.example and RUNBOOK.md named none of them: set in .env, they never
    reached the server, and both channels stayed off on the plant's machine. Every key either reads is passed on
    empty unless set, and named where the mail settings are.
    """

    def keys(self):
        from apps.gst.gsp import SETTINGS_KEYS

        settings_py = (Path(settings.BASE_DIR) / "config" / "settings.py").read_text()
        whatsapp = sorted(set(re.findall(r"os\.environ\.get\(\"(WHATSAPP_\w+)\"", settings_py)))
        self.assertIn("WHATSAPP_TOKEN", whatsapp)
        return whatsapp + [f"ERP_GSP_{key.upper()}" for key in SETTINGS_KEYS]

    def test_the_container_is_given_every_key(self):
        environment = yaml.safe_load(COMPOSE.read_text())["services"]["web"]["environment"]
        for key in self.keys():
            with self.subTest(key=key):
                self.assertEqual(environment.get(key), "${%s:-}" % key)

    def test_the_example_and_the_runbook_name_every_key(self):
        example = (Path(settings.BASE_DIR) / ".env.example").read_text().splitlines()
        runbook = (Path(settings.BASE_DIR) / "RUNBOOK.md").read_text()
        for key in self.keys():
            with self.subTest(key=key):
                self.assertIn(f"{key}=", example)
                self.assertRegex(runbook, rf"(?m)^{key}=")
