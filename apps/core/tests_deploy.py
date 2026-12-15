"""
docker-compose.yml read as compose reads it (O690). g97 wrote a value whose message held ": " unquoted, and the
whole file became unreadable: `docker compose up` would have refused to start anything, and no test read the file.
"""

from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

COMPOSE = Path(settings.BASE_DIR) / "docker-compose.yml"


class TheComposeFileReadsTests(SimpleTestCase):
    def setUp(self):
        self.compose = yaml.safe_load(COMPOSE.read_text())

    def test_it_reads_and_runs_the_plants_services(self):
        self.assertEqual(sorted(self.compose["services"]), ["backup", "db", "offsite", "proxy", "web"])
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
        for name in ("web", "backup", "offsite"):
            mounts = [volume for volume in self.compose["services"][name]["volumes"] if ":/backups" in volume]
            with self.subTest(service=name):
                self.assertEqual([mount.split(":/backups")[0] for mount in mounts], ["${BACKUP_HOST_DIR:-./backups}"])
