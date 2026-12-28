"""
Drive wave 2's manufacturing screens on the demo plant as the people who use them; write what each showed.
Usage: python drive.py <base_url> <out_dir> [<user>:<path>[|<path>...]] ...
"""
import json
import os
import re
import sys

from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1], sys.argv[2]
PASSWORD = "DemoPlant-2026"
PLAN = []
for arg in sys.argv[3:]:
    user, paths = arg.split(":", 1)
    PLAN.append((user, paths.split("|")))


def safe(path):
    return re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")[:60]


report = []
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
    for user, paths in PLAN:
        context = browser.new_context(viewport={"width": 1500, "height": 1000})
        page = context.new_page()
        bad, errors = [], []
        page.on("response", lambda r: bad.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 400 else None)
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(f"{BASE}/app/")
        page.fill("#id_username", user)
        page.fill("#id_password", PASSWORD)
        page.click("button[type=submit]")
        page.locator("nav.rail").wait_for(timeout=60000)
        for path in paths:
            del bad[:], errors[:]
            page.goto(f"{BASE}/app{path}")
            try:
                page.locator("main h1, main h2").first.wait_for(timeout=30000)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"no heading: {exc}")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1500)
            shot = os.path.join(OUT, f"{user}_{safe(path)}.png")
            page.screenshot(path=shot, full_page=True)
            text = page.locator("main").inner_text() if page.locator("main").count() else page.inner_text("body")
            report.append({"user": user, "path": path, "url": page.url, "bad": list(bad), "errors": list(errors),
                           "text": text[:4000], "shot": shot})
        context.close()
    browser.close()
with open(os.path.join(OUT, "report.json"), "w") as f:
    json.dump(report, f, indent=1)
for row in report:
    print("=" * 100)
    print(row["user"], row["path"], "->", row["url"])
    if row["bad"]:
        print("  BAD:", row["bad"])
    if row["errors"]:
        print("  CONSOLE:", row["errors"][:5])
    print(row["text"][:2500])
