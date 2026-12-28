"""Run audit_invariants' "reported without the period" check alone (the whole audit takes 40 minutes at load 16)."""
import os, sys
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from apps.core.management.commands.audit_invariants import Command, OUR_APPS, app_sources
findings = Command().reported_without_the_period(list(OUR_APPS), app_sources())
for kind, text in findings:
    print(kind, "|", text)
print(len(findings), "finding(s)")
