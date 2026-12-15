"""
The gate's dependency audit (O689, the review panel's developer and security seats): every pin in requirements.txt
asked of PyPI's advisories by pip-audit, and the office application's shipped packages of npm's by npm audit. A
published vulnerability fails the ui lane unless deps_allowed.txt lets it through until a day, for a reason.

Until this ran, Django 5.2.17, Django REST framework 3.18.1 and cryptography 44.0.2 carried 22 published
vulnerabilities and nothing said so. Prints one line the gate line reads:

    deps: 11 Python pins, 4 shipped npm packages asked; 0 allowed; 0 refused
"""

import datetime
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
# npm's severities, least first: a shipped package at moderate or above fails.
SEVERE = ("moderate", "high", "critical")


def allowed(today):
    kept = {}
    with open(os.path.join(HERE, "deps_allowed.txt"), encoding="utf-8") as listed:
        for line in listed:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            ident, until, *_why = line.split(maxsplit=2)
            if datetime.date.fromisoformat(until) >= today:
                kept[ident] = until
    return kept


def python_findings():
    tool = os.path.join(ROOT, ".venv", "bin", "pip-audit")
    done = subprocess.run([tool, "-r", os.path.join(ROOT, "requirements.txt"), "--no-deps", "--disable-pip",
                           "--format", "json", "--progress-spinner", "off"], capture_output=True, text=True)
    if done.returncode not in (0, 1) or not done.stdout.strip():
        raise SystemExit(f"deps: pip-audit could not ask ({done.returncode}): {done.stderr.strip()[-300:]}")
    report = json.loads(done.stdout)
    packages = report["dependencies"] if isinstance(report, dict) else report
    found = [(vuln["id"], f"{package['name']} {package['version']}") for package in packages
             for vuln in package.get("vulns", [])]
    return len(packages), found


def npm_findings():
    done = subprocess.run(["npm", "audit", "--omit=dev", "--json"], cwd=os.path.join(ROOT, "frontend"),
                          capture_output=True, text=True)
    try:
        report = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise SystemExit(f"deps: npm audit could not ask ({done.returncode}): {done.stderr.strip()[-300:]}") from None
    if "vulnerabilities" not in report:
        raise SystemExit(f"deps: npm audit could not ask: {str(report)[:300]}")
    found = []
    for name, entry in report["vulnerabilities"].items():
        if entry.get("severity") not in SEVERE:
            continue
        for via in entry.get("via", []):
            if isinstance(via, dict):
                found.append((via.get("url", "").rsplit("/", 1)[-1] or f"npm-{via.get('source')}",
                              f"{name} {entry.get('range', '')}".strip()))
    shipped = report.get("metadata", {}).get("dependencies", {}).get("prod", 0)
    return shipped, found


def main():
    today = datetime.date.today()
    let_through = allowed(today)
    pins, python = python_findings()
    shipped, npm = npm_findings()
    findings = sorted(set(python + npm))
    passed = [finding for finding in findings if finding[0] in let_through]
    refused = [finding for finding in findings if finding[0] not in let_through]
    for ident, what in passed:
        print(f"  allowed until {let_through[ident]}: {ident} ({what})")
    for ident, what in refused:
        print(f"  REFUSED: {ident} ({what})")
    print(f"deps: {pins} Python pins, {shipped} shipped npm packages asked; {len(passed)} allowed; "
          f"{len(refused)} refused")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
