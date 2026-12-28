export const meta = {
  name: 'erp-wave3-integrate',
  description: 'Integrate wave 3 onto waves 1+2, register every left item, get the suite green, run the real migration squash, then review adversarially and correct',
  phases: [
    { title: 'Integrate', detail: 'cherry-pick the five wave 3 areas onto 57248f7c; draft the register rows in parallel' },
    { title: 'Green', detail: 'apply the rows, fix the small exact ones, full SQLite suite green' },
    { title: 'Squash', detail: 'run the real squash on the integrated tree and re-prove it' },
    { title: 'Review', detail: 'three independent reviewers: integration, squash, fixes and register' },
    { title: 'Correct', detail: 'fix every confirmed finding' },
  ],
}

const TREE = '/home/user/work/w123-int'
const COMMON = `
Context. This is the ERP in /home/user/hello-world (Django 5.2 + DRF + React). Read CLAUDE.md's rules as they apply; docs/handoff/fix_common.md holds the shared brief. Python is .venv/bin/python (the venv /home/user/work/venv). Tests: PYTHONPATH=scripts/gate .venv/bin/python manage.py test <labels> --settings=fastsettings --exclude-tag migration. Browser tests need PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium and a built frontend (cd frontend && npm run build). PostgreSQL: postgres://erp:erp@localhost:5432/<db> (PGPASSWORD=erp for psql).
Hard rules for this run:
- Never git stash (worktrees share one stash). Never push anything and never move a branch other than claude/erp-w123-int. Never touch /home/user/hello-world's checked-out branch, the w3-* or w12-* worktrees (read them only), or databases you did not make.
- Commit with: git -c user.name=Claude -c user.email=noreply@anthropic.com commit -F <file>. A code commit's message ends with the line "Gate: {GATE}", a blank line, then exactly these two trailer lines:
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01XQiMmxK5wWbnQzkh2yM2yK
A commit that changes only docs/ ends "Gate: documentation only (docs/). No application code or test changed." then the blank line and the same trailers. Lines at most 118 characters. Never put a model name or id in a commit.
- A register row (docs/RISKS.md "Open defects") comes off only in the commit that fixes it, and that commit's subject names its id. A defect you see and do not fix gets a row; a report alone is not a record.
- Suite, then audit_invariants, then makemigrations --check, then commit: never in one command (mistake 9). Read a number off output before typing it anywhere.
- Do not hide a step's output whose failure matters (no 2>/dev/null, no | tail -1 on a command whose exit you need).
- Detached long jobs: setsid nohup ... >log 2>&1 </dev/null & and poll the log; a Bash call has a 10-minute limit.
- The machine has 4 cores. Run heavy tests with nice -n 5 and at most --parallel 4 when you are the only heavy job, --parallel 2 otherwise.
- Write scratch scripts and logs under /home/user/work/calc_w123/ (make it), never in the tree.
`

phase('Integrate')
const [integ, rows] = await parallel([
  () => agent(`${COMMON}
Your task: integrate wave 3 onto the merged waves 1+2 tree, as one linear branch, in a new worktree.

1. From /home/user/hello-world run: git worktree add -b claude/erp-w123-int ${TREE} 57248f7c . (57248f7c is the waves 1+2 tip in /home/user/work/w12-int; it is not pushed but the commit is in the shared repository.) Check the add succeeded; do not hide its output.
2. Wave 3 was built in five worktrees, all from base ce0df551, which is an ancestor of 57248f7c. Cherry-pick each area's whole range ce0df551..<tip>, in this order (chosen so the later area is the one whose migrations get renumbered): w3-fix (2167b394), w3-portal (ac403d54), w3-acct (576f9d07), w3-trade (f2f6b95c), w3-gst (9a772d32). Verify each tip with git -C /home/user/work/w3-<area> rev-parse HEAD first; if a tip moved, use the worktree's HEAD and say so. /home/user/work/pick_range.sh <range> cherry-picks a range and resolves docs/RISKS.md conflicts row by row (resolve_rows.py), stopping on any other conflict. Resolve every other conflict by hand so both sides' intent survives (shared files such as apps/core/management/commands/setup_roles.py, frontend/src/app/registry.ts, groups.ts, the i18n files, apps/web/load_demo.py, config/settings.py, config/urls.py, apps/sales/brokers.py, which both trade and gst edited). Read both sides' commits before choosing. Never drop a side's change to make a conflict go away.
3. Migration numbers collide. Expected: accounting 0052/0053 in both acct and gst; purchasing 0109/0110/0111 in both trade and gst. Renumber gst's: accounting 0052_tds_thresholds_dated -> 0054, 0053_duedaterule_tdsfigure_tdsstatement -> 0055; purchasing 0109_tdscharge -> 0114, 0110_broker_bill_tds_deposit -> 0115, 0111_tds_charge_on_a_broker_bill -> 0116. Re-point every dependency so each app's history is one line (no merge migrations): gst's renumbered files depend on the previous app leaf, and every migration and test that names an old name (gst 0019-0023's dependencies, MigrationExecutor tests' migrate_from/migrate_to, anything grepping the name) names the new one. Check for any other collision across all apps the same way (sales, core, manufacturing, assets, portal). Do the renumbering in its own commit, subject "w3 integration: gst's migrations numbered after acct's and trade's", right after the gst picks. Then prove the graph: .venv/bin/python manage.py showmigrations --plan > /home/user/work/calc_w123/plan.txt 2>&1 (exit 0, read it), makemigrations --check --dry-run (No changes detected), manage.py check. Read every renumbered file's dependencies yourself (mistake 8).
4. Wave 3 adds a new app, apps.portal. Make sure every list that enumerates apps includes it where it should: INSTALLED_APPS, scripts/gate/lane.sh's PostgreSQL lane labels (pg-a/pg-b/pg-c list apps by name; add apps.portal to pg-c), scripts/gate's migration counting and screen/deps audits, apps/web/tests.py registry checks, setup_roles. Grep for a list of app labels such as "apps.quality" to find them. One commit if anything was missing.
5. Sanity, not the whole suite (a later stage runs that): manage.py check; makemigrations --check; audit_invariants (nice -n 5; it takes about 20 minutes); and targeted tests of the files the conflict resolutions touched, under fastsettings, --parallel 2. Fix anything your resolutions broke, in a commit whose subject starts "w3 integration:". Do not fix defects that existed on an area's own tip; list them.
Return what you picked (counts per area), every conflict and how you resolved it, every renumbering, the final tip, and anything you saw broken.`,
    { label: 'integrate', phase: 'Integrate', schema: {
      type: 'object',
      properties: {
        tip: { type: 'string' },
        picked: { type: 'array', items: { type: 'string' } },
        conflicts: { type: 'array', items: { type: 'string' } },
        renumbered: { type: 'array', items: { type: 'string' } },
        checks: { type: 'array', items: { type: 'string' } },
        broken_seen: { type: 'array', items: { type: 'string' } },
      },
      required: ['tip', 'picked', 'conflicts', 'renumbered', 'checks', 'broken_seen'],
    } }),
  () => agent(`${COMMON}
Your task: draft the register rows for everything wave 3 left undone. You edit NO worktree; you write one file.

Sources, read them all:
- /home/user/work/reports/w3-*.md (18 reports: gst part1-3 and fix, acct part1-2 and fix, trade part1-3 and fix, portal part1-3 and fix, fix part1-2 and fix). Each has a "left" / "Defects seen and not fixed" / "Not done" part.
- The workflow journals with each agent's returned "left" list: /root/.claude/projects/-home-user-hello-world/2ec41226-46f2-5ea2-a139-e69651007cc2/subagents/workflows/wf_5b332274-fc5/journal.jsonl, and the earlier wave 3 runs in the same folder (wf_69745067-bad, wf_a34bbd4c-fa0, wf_5999c251-3d9): lines with "type":"result" hold each agent's result; review results hold findings, correct results hold "left".
- The current register: /home/user/work/w12-int/docs/RISKS.md ("Open defects" and the limitations), plus each wave 3 area's changes to it: git -C /home/user/work/w3-<area> diff ce0df551..HEAD -- docs/RISKS.md (rows those areas removed are fixed). Also docs/STATUTORY_REVIEW.md section 15 (questions for the tax adviser) in w12-int.

For every left item: drop it if a later commit in its area fixed it (check the area's git log and code, not just the report; later correction stages often fixed what an earlier part left), or if an open row already says the same (then note the row id). Otherwise write a row. Items that are only "not run here" verification (PostgreSQL lane, Kolkata zone, migration lane) are not defects: list them separately as verification_left. Items that say a test already fails at ce0df551 are defects (a failing test is never a flake) and get a row unless fixed later.

Write /home/user/work/w3_left_rows.md containing:
(a) the rows, ready to paste into docs/RISKS.md's Open defects table, in exactly the existing rows' format and column order (read several existing rows first), numbered from O881 upward with no gaps (O880 is reserved for the squash; check nothing in w12-int or any w3 tree already uses O881+). Day seen: the date of the report that saw it (26 or 27 Dec 2026, written as the existing rows write dates). Say in each row what is wrong in terms of money or state, where (file and function), and who it waits on if not the code (owner, accountant, tax adviser).
(b) any additions for docs/STATUTORY_REVIEW.md section 15, one numbered question each, in that section's format, for items that wait on the tax adviser, each naming its O-row.
(c) a list of the rows that are small and exact enough to fix now: the report gives the exact change or it is a one- or two-file change with no owner or tax decision, and it does not need new design (docstring fixes, a settings name in docker-compose/.env.example, a timeout scaled by GATE_BROWSER_SLOWDOWN, a missing select_related, a picker narrowed, a known failing test whose cause is understood). Mark the rest as staying open.
Return the counts and lists.`,
    { label: 'register-draft', phase: 'Integrate', schema: {
      type: 'object',
      properties: {
        file: { type: 'string' },
        rows: { type: 'array', items: { type: 'object', properties: { id: { type: 'string' }, summary: { type: 'string' }, waits_on: { type: 'string' }, fix_now: { type: 'boolean' } }, required: ['id', 'summary', 'waits_on', 'fix_now'] } },
        statutory_questions: { type: 'array', items: { type: 'string' } },
        dropped: { type: 'array', items: { type: 'string' } },
        verification_left: { type: 'array', items: { type: 'string' } },
      },
      required: ['file', 'rows', 'statutory_questions', 'dropped', 'verification_left'],
    } }),
])

if (!integ) { log('integration agent returned nothing; stopping'); return { integ, rows } }

phase('Green')
const green = await agent(`${COMMON}
Your task: in ${TREE} (branch claude/erp-w123-int, tip ${integ.tip}), make the whole suite green on SQLite and close the small gaps wave 3 left.

The integrator's report: ${JSON.stringify(integ).slice(0, 6000)}
The register draft: ${rows ? '/home/user/work/w3_left_rows.md' : '(the drafting agent failed: draft the rows yourself from /home/user/work/reports/w3-*.md first)'}.

1. Apply the draft rows to docs/RISKS.md's Open defects and its section 15 additions to docs/STATUTORY_REVIEW.md, in one docs-only commit, subject "RISKS: O881 to O<last> registered from wave 3's reports". Check the ids are unused and in order first.
2. For each row marked fix-now: fix it properly (the root cause; name the reverse and edit paths of any guard), with a test that fails without the fix where the row is about behaviour, in its own commit whose subject names the id and which removes that row. Statutory or owner rows are never fix-now. If a fix-now row turns out bigger than it looked, leave it open and say why.
3. Run the whole suite: cd frontend && npm ci if node_modules is missing, npm run build; then PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium PYTHONPATH=scripts/gate nice -n 5 .venv/bin/python manage.py test apps --settings=fastsettings --exclude-tag migration --parallel 4, detached, logging to /home/user/work/calc_w123/suite1.log. Read the summary and every failure. For each failure work out whether the code or the test is wrong (mistake 7: reconstruct the number by hand; never adjust an assertion to match output), fix the root cause, re-run the failing modules, and when all are fixed re-run the whole suite once more on the final tree. Failures that already happen on an area's own tip or at ce0df551 are not exempt: they are this tree's now. Known ones reported by the builders: core tests_permissions (purchasing BillSerializer released/releasable), core tests_plant_name (apps/web/demo_sal.py names the demo company), accounting tests_restatement EveryEventAsksTheRestatementTests (sales.brokercommission), sales tests_b2cl_migration (tag migration; migrates back past SalesSettings' table). A failure you cannot fix gets a row and you say so; never skip, disable or quarantine a test.
4. Then audit_invariants (no findings), makemigrations --check (no changes), cd frontend && npx tsc --noEmit && npx vitest run, python3 scripts/gate/registercheck.py 57248f7c HEAD (0 rows), and the screen-key check the ui lane runs (read scripts/gate/lane.sh's ui lane for the exact commands and run them).
Return the final tip, each row fixed with its commit, each failure found with its cause and fix, the final suite counts exactly as printed, and anything left.`,
  { label: 'green', phase: 'Green', schema: {
    type: 'object',
    properties: {
      tip: { type: 'string' },
      rows_applied: { type: 'string' },
      fixed: { type: 'array', items: { type: 'string' } },
      failures: { type: 'array', items: { type: 'string' } },
      suite: { type: 'string' },
      checks: { type: 'array', items: { type: 'string' } },
      left: { type: 'array', items: { type: 'string' } },
    },
    required: ['tip', 'rows_applied', 'fixed', 'failures', 'suite', 'checks', 'left'],
  } })
if (!green) { log('green agent returned nothing; stopping'); return { integ, rows, green } }

phase('Squash')
const squash = await agent(`${COMMON}
Your task: run the real migration squash (register row O879, decided by the owner) on the integrated tree ${TREE} (tip ${green.tip}), after which every app's history is a few fresh migrations that replace the old ones.

A rehearsal already did this on the waves 1+2 tip and was reviewed and corrected. Read all of /home/user/work/reports/sq-rehearsal.md first, especially its section on running it after wave 3, and the rehearsal branch claude/erp-squash-rehearsal in /home/user/work/sq-rehearsal (7 commits on 57248f7c: 2978297a script and classification, 009e17c3 generated migrations, 61a927cd step tests and guard and lane, 49414241 classification refusals and FRESH_REFS, 36c40c9e regenerated migrations, 9e1c3d7a migrate.py guard and the pre-squash-2026 tag, 5f6ca0b6 purchasing zero fix). The review's findings and the correction are in that report (R1-R14).

1. Bring over the script, its classification, the guard (apps/core/management/commands/migrate.py), the tests and the docs changes: cherry-pick the non-generated commits (resolve conflicts by intent), but NEVER cherry-pick the generated migration files (009e17c3, 36c40c9e): the script must write them fresh from this tree's history, which now includes wave 3's 40-odd migrations.
2. Run the script's --check. Wave 3 brought new special operations (RunPython seeds and fills: e.g. assets 0011's fill, trade's obligation rules and realisation period loaded, gst's dated statutory figures, core 0062/0063, portal 0001, manufacturing 0100-0102). Classify each by reading it: a seed whose rows a fresh database needs is CARRY-SEED (frozen values, as R13 says: obligation rules, realisation period, dated GST/TDS figures), a fill of existing rows is DROP-ROWFIX with its reason, anything the models cannot describe is CARRY-SCHEMA. Never classify by name alone (the rehearsal's survey found several "known seeds" were not seeds). The portal's tables need the change-log trigger and the app role's grants like every other product table: check web's carried migration runs after portal's and covers it (R13).
3. The tag: the procedure makes an annotated tag pre-squash-2026 on the parent of the squash commit. Create it locally only (do not push it). Then run the script for real on a clean checkout of that parent as the procedure says, commit the generated migrations, and bring the step-test removals and lane changes as the rehearsal did. O879 comes off in the squash commit; O880 (the remaining build cost, measured) goes on with this tree's numbers.
4. Re-prove, with this tree's numbers read off output: (a) schema on PostgreSQL: old history (at the tag) and fresh history build the same catalogue and normalised pg_dump (databases named sq_w3_*; drop them at the end; a build from nothing takes 30-45 minutes, so run old and new builds detached at the same time); (b) seed rows equal or each difference explained; (c) replaces: a copy of the old-history database migrated with the new code says No migrations to apply and its schema is unchanged; (d) SQLite builds from nothing; (e) time old vs new; (f) an unclassified RunPython is refused. Update apps/web/tests_fresh_build.py's pinned lists (trigram names, the app role's rights) for wave 3's tables. Then the migration-tagged tests on PostgreSQL and SQLite, the squash script and guard tests, audit_invariants, makemigrations --check, registercheck 57248f7c HEAD.
5. R14 (the whole suite over the fresh history on PostgreSQL without fastsettings) is what the gate's pg-a/pg-b/pg-c lanes do (they build the test database from migrations under the default settings): confirm that by reading scripts/gate/lane.sh, and do not run it here. Add the RUNBOOK step for the pg_trgm extension (decided: the code keeps warning and carrying on; setup makes the extension).
Return the tag's commit, the squash commits, the new tip, the counts (old files, fresh files, operations), every proof with its numbers, and anything left.`,
  { label: 'squash', phase: 'Squash', schema: {
    type: 'object',
    properties: {
      tag_commit: { type: 'string' },
      tip: { type: 'string' },
      commits: { type: 'array', items: { type: 'string' } },
      counts: { type: 'string' },
      proofs: { type: 'array', items: { type: 'object', properties: { name: { type: 'string' }, passed: { type: 'boolean' }, detail: { type: 'string' } }, required: ['name', 'passed', 'detail'] } },
      left: { type: 'array', items: { type: 'string' } },
    },
    required: ['tag_commit', 'tip', 'commits', 'counts', 'proofs', 'left'],
  } })
if (!squash) { log('squash agent returned nothing; stopping'); return { integ, rows, green, squash } }

phase('Review')
const FINDINGS = {
  type: 'object',
  properties: {
    findings: { type: 'array', items: { type: 'object', properties: {
      id: { type: 'string' }, severity: { type: 'string', enum: ['important', 'should-fix', 'nit'] },
      file: { type: 'string' }, claim: { type: 'string' }, evidence: { type: 'string' }, fix: { type: 'string' } },
      required: ['id', 'severity', 'file', 'claim', 'evidence', 'fix'] } },
    checked_and_fine: { type: 'array', items: { type: 'string' } },
  },
  required: ['findings', 'checked_and_fine'],
}
const RV = `${COMMON}
You are an independent reviewer. Your job is to find what is wrong, not to confirm the work. Read the tree ${TREE} (branch claude/erp-w123-int, tip ${squash.tip}); do not commit to it or edit it. For experiments make your own worktree under /home/user/work/rv_<your name>/ (git worktree add --detach) and remove it when done; PostgreSQL databases you make are named rv_<your name>_* and dropped at the end. Two other reviewers run beside you: nice -n 10 and --parallel 2 at most. Every finding needs evidence you produced (a command and its output, a probe with numbers), not a reading alone; a finding without evidence is a question, so say so. Report severity honestly: important = money, stock, tax or data wrong or lost, or the gate cannot pass; should-fix = a real defect of lesser harm; nit = wording or style.`
const reviews = await parallel([
  () => agent(`${RV}
Your name: integ. Review the integration of wave 3 onto 57248f7c. The integrator said: ${JSON.stringify(integ).slice(0, 5000)}
Check: every change in each wave 3 area's range (ce0df551..<tip> of /home/user/work/w3-fix, w3-portal, w3-acct, w3-trade, w3-gst) is present in the tree unless a later commit deliberately superseded it (diff each file both sides touched; look hardest at conflict resolutions and at files two areas edited, e.g. apps/sales/brokers.py, setup_roles.py, registry.ts, i18n, load_demo, settings); no register row that wave 3 removed is back and none wave 1+2 or wave 3 added was lost; the pre-squash history at the tag pre-squash-2026 (git rev-parse pre-squash-2026) is one line per app and migrates from nothing (prove on SQLite in your worktree: it takes about 45 minutes, run it detached); apps.portal is in every gate lane and app list it belongs in; roles: every new screen in registry.ts names the permission its endpoint checks, and a person in the role can do the flow (apps/core/tests_roles.py style), and one who is not cannot.`,
    { label: 'review:integ', phase: 'Review', schema: FINDINGS }),
  () => agent(`${RV}
Your name: squash. Break the real squash. The squash agent said: ${JSON.stringify(squash).slice(0, 6000)}
The rehearsal's review (R1-R14 in /home/user/work/reports/sq-rehearsal.md) is your starting point, not your limit. Look hardest at what wave 3 added: each new special operation's classification (read the operation; a seed classified as a fill loses rows on a fresh database; a frozen seed must carry the values the old history ends with, compare row by row on PostgreSQL), the portal's tables (change-log trigger and app-role grants on a fresh build), FRESH_REFS (no new project reference unlisted), the tag and guard, the step tests removed (none removed whose step is still in the history), and the proofs' numbers (re-derive at least the schema comparison yourself).`,
    { label: 'review:squash', phase: 'Review', schema: FINDINGS }),
  () => agent(`${RV}
Your name: fixes. Review the green stage and the register. The green agent said: ${JSON.stringify(green).slice(0, 6000)}
Check: (1) every left item in /home/user/work/reports/w3-*.md and in the wave 3 journals (/root/.claude/projects/-home-user-hello-world/2ec41226-46f2-5ea2-a139-e69651007cc2/subagents/workflows/wf_5b332274-fc5/journal.jsonl, "left" lists) is either fixed in the tree, an open row in docs/RISKS.md, or dropped for a reason that holds (verify the reason in code); (2) each fix the green stage made: right root cause, reverse/edit/delete paths of any guard covered, a test that fails without it (prove by reverting the fix in your worktree and running the test), its row removed in the same commit and named in the subject; (3) each suite failure it fixed: was the code or the test wrong, and was the assertion ever bent to match output (mistake 7); (4) the audit skill's shapes (.claude/skills/audit/SKILL.md) against wave 3's new money and stock paths: export papers and IGST refund write-off, licences and scrips, 26AS match, broker 194H challan and interest, free-sample reversal, vendor bank files and their return, balance confirmations, Schedule II depreciation, WhatsApp sends, portal papers. Mirror gaps first.`,
    { label: 'review:fixes', phase: 'Review', schema: FINDINGS }),
])

phase('Correct')
const all = reviews.filter(Boolean).flatMap((r, i) => (r.findings || []).map(f => ({ reviewer: ['integ', 'squash', 'fixes'][i], ...f })))
const actionable = all.filter(f => f.severity !== 'nit')
log(`${all.length} findings, ${actionable.length} important or should-fix; ${reviews.filter(x => !x).length} reviewer(s) returned nothing`)
const correct = actionable.length ? await agent(`${COMMON}
Your task: in ${TREE} (branch claude/erp-w123-int, tip ${squash.tip}), work through every review finding below. For each: first reproduce it (the reviewer's evidence is a claim until you see it); if it is wrong, say why with your own evidence; if it is right, fix the root cause with a test that fails without the fix, in a commit whose subject starts "w3 review:" (and names a register row if it closes one). A finding you confirm but cannot fix properly gets a register row (next free O-id) in the same commit series, and you say so. If a fix touches migrations after the squash, a new migration on top of the fresh ones is right (numbered by makemigrations, past the squashed numbers); never edit the fresh squashed files by hand, and if the squash itself must change, re-run its script and re-prove (a)-(c) on PostgreSQL. Nits: fix only those plainly correct and touching files you already change.
Findings: ${JSON.stringify(actionable)}
After the fixes: the tests of every module you touched, then the whole suite once on SQLite (fastsettings, --exclude-tag migration, --parallel 4, nice -n 5, detached; read every failure and fix it), audit_invariants, makemigrations --check, the migration-tagged tests of any app whose migrations you touched, cd frontend && npx tsc --noEmit && npx vitest run && npm run build if you touched the frontend, registercheck 57248f7c HEAD. Write a report to /home/user/work/reports/w123-int.md covering the whole run: integration, rows, green fixes, the squash and its proofs, the review findings and what you did with each.`,
  { label: 'correct', phase: 'Correct', schema: {
    type: 'object',
    properties: {
      tip: { type: 'string' },
      fixed: { type: 'array', items: { type: 'string' } },
      refuted: { type: 'array', items: { type: 'string' } },
      registered: { type: 'array', items: { type: 'string' } },
      suite: { type: 'string' },
      checks: { type: 'array', items: { type: 'string' } },
      report: { type: 'string' },
    },
    required: ['tip', 'fixed', 'refuted', 'registered', 'suite', 'checks', 'report'],
  } }) : null

return { integ, rows, green, squash, reviews, correct }
