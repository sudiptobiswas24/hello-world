"""
Split the worktree into two commits: A (L14) and B (the GSP adapter), without git stash.

  python3 split.py backup    copy every changed and new file to ../full/
  python3 split.py a         leave only L14 in the worktree (GSP files moved out, mixed files cut down)
  python3 split.py restore   put every file back from ../full/
"""
import pathlib
import shutil
import subprocess
import sys

TREE = pathlib.Path("/home/user/work/w3-gst")
FULL = pathlib.Path("/home/user/work/calc_w3-gst/full")
GSP_ONLY_CHANGED = ["apps/gst/views.py", "apps/gst/serializers.py", "apps/gst/ewaybill.py",
                    "frontend/src/modules/gst/EInvoiceForm.tsx", "frontend/src/modules/gst/EwayBillForm.tsx"]
GSP_ONLY_NEW = ["apps/gst/gsp.py", "apps/gst/portal.py", "apps/gst/migrations/0020_portal_exchanges_and_road_updates.py",
                "apps/gst/tests_gsp.py", "frontend/src/modules/gst/portal.tsx"]


def git(*args):
    return subprocess.run(["git", *args], cwd=TREE, check=True, capture_output=True, text=True).stdout


def files():
    changed = git("diff", "--name-only", "HEAD").split()
    new = git("ls-files", "--others", "--exclude-standard").split()
    return changed + new


def backup():
    if FULL.exists():
        sys.exit(f"{FULL} exists already: restore from it or remove it first")
    for name in files():
        target = FULL / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(TREE / name, target)
    (FULL / "MANIFEST").write_text("\n".join(files()) + "\n")
    print("backed up", len(files()), "files")


def replace_once(text, old, new):
    assert text.count(old) == 1, old[:80]
    return text.replace(old, new)


def einvoice_l14():
    head = git("show", "HEAD:apps/gst/einvoice.py")
    full = (FULL / "apps/gst/einvoice.py").read_text()
    # The 30-day paragraph of "Not built".
    start = full.index("- The 30-day window.")
    end = full.index("- Reverse charge, e-commerce operators")
    old_start = head.index("- The 30-day window.")
    old_end = head.index("- Reverse charge, e-commerce operators")
    text = head[:old_start] + full[start:end] + head[old_end:]
    text = replace_once(text, "LATE_AFTER_DAYS = 30\n", "")
    # warnings()
    start, end = full.index("    def warnings(self):"), full.index("    @transaction.atomic\n    @serialised(\"irn\")\n    def record(")
    old_start = text.index("    def warnings(self):")
    old_end = text.index("    @transaction.atomic\n    @serialised(\"irn\")\n    def record(")
    text = text[:old_start] + full[start:end] + text[old_end:]
    # build(): the rate check before the payload.
    marker = "    rate = invoice.exchange_rate or Decimal(\"1\")\n    seller = p.seller()\n"
    start = full.index("    # The portal is never sent a rate the law did not set")
    end = full.index(marker)
    text = replace_once(text, marker, full[start:end] + marker)
    return text


def models_l14():
    full = (FULL / "apps/gst/models.py").read_text()
    full = replace_once(full, "from .ewaybill import EwayBillUpdate  # noqa: E402,F401\n", "")
    return replace_once(full, "from .portal import PortalExchange  # noqa: E402,F401\n", "")


def browser_l14():
    full = (FULL / "apps/web/tests_browser_w3gst.py").read_text()
    head_end = full.index("import datetime")
    dated = full[full.index("class DatedGstRatesInTheBrowserTests"):]
    docstring = ('"""\nw3-gst: the GST figures and rates the law sets from a day (L14), kept and confirmed by the Controller '
                 'and read by\nthe GST Officer, who cannot confirm them.\n"""\n\n')
    imports = ("import datetime\nimport re\n\nfrom django.contrib.staticfiles.testing import StaticLiveServerTestCase\n\n"
               "try:\n    from playwright.sync_api import expect\nexcept ImportError:  # pragma: no cover - the base "
               "class skips, saying why\n    expect = None\n\nfrom apps.gst.figures import FigureKind, figure_on\n"
               "from apps.gst.rates import GstRate\nfrom apps.gst.tests_einvoice import EInvoiceTestCase\n\n"
               "from .tests_browser import BrowserMixin\n\n\n")
    assert head_end > 0
    return docstring + imports + dated


def stage_a():
    if not FULL.exists():
        sys.exit("back up first")
    git("checkout", "HEAD", "--", *GSP_ONLY_CHANGED)
    for name in GSP_ONLY_NEW:
        (TREE / name).unlink()
    (TREE / "apps/gst/einvoice.py").write_text(einvoice_l14())
    (TREE / "apps/gst/models.py").write_text(models_l14())
    (TREE / "apps/web/tests_browser_w3gst.py").write_text(browser_l14())
    print("worktree holds L14 only")


def restore():
    for name in (FULL / "MANIFEST").read_text().split():
        target = TREE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FULL / name, target)
    print("restored")


{"backup": backup, "a": stage_a, "restore": restore}[sys.argv[1]]()
