export const meta = {
  name: 'erp-squash-rehearsal',
  description: 'Rehearse squashing every app migration history into fresh starting migrations on the waves 1+2 tree, prove the schema and seed rows match on PostgreSQL, then adversarially review and correct',
  phases: [
    { title: 'Survey', detail: 'special operations; migration tests and references to the history' },
    { title: 'Rehearse', detail: 'squash script, classification, fresh migrations, proofs' },
    { title: 'Review', detail: 'independent attempt to break the squash' },
    { title: 'Correct', detail: 'fix confirmed findings, re-prove' },
  ],
}

const CONTEXT = `
You are working on the Django 5.2 ERP in this repository (CLAUDE.md is loaded for you; its rules apply).

THE TASK: the owner decided (row O879 in docs/RISKS.md) to squash each app's migration history into fresh starting
migrations before any real database is built from it. Every migration-tagged test undoes and redoes the history after
its own step, so the gate's migration lane now takes about 10 hours of a 13-hour gate, and grows with every wave.
No production or plant database exists yet. This run is a REHEARSAL on the waves 1+2 tree. Wave 3 is being built
elsewhere and will add migrations, so the real squash will be re-run on the integrated tree after wave 3 lands:
everything you produce must be a re-runnable script plus a classification that FAILS LOUDLY on any special operation
it has not classified.

WHERE: the rehearsal worktree /home/user/work/sq-rehearsal (branch claude/erp-squash-rehearsal, local only), at
57248f7c. .venv and frontend/node_modules are linked. 12 apps have migrations under apps/*/migrations: 605 files,
69 contain RunPython, none RunSQL or SeparateDatabaseAndState. Known special things (verify, do not trust):
- trigram indexes built by apps.core.trigram.trigram_indexes in accounting 0016, inventory 0033, purchasing 0044,
  sales 0043 (*_list_indexes);
- the books' change log, apps/core/ledger_log.py: web 0001-0003 create a function, a trigger on every product table,
  database roles and grants; core/apps.py connects post_migrate -> ledger_log.grant_after_migrate and
  make_the_numbering_row; settings.py explains the two roles (DATABASE_URL app role, DATABASE_OWNER_URL owner role,
  ERP_DATABASE_AS_OWNER=1 for migrations; the test lanes use one role);
- sealing migrations core 0041 and hr 0045 (apps.core.sealed);
- holds-money marks hr 0019 and purchasing 0058 via apps/accounting/migrations/_holds_money.py;
- seeds such as TDS rates by date (accounting 0030), bank rate (accounting 0039), tax depreciation blocks (assets 0008),
  core 0023 attachments, core 0043 edit log, manufacturing 0001/0059/0088/0099 and others.

HARD RULES:
- Work only inside /home/user/work/sq-rehearsal, a second scratch worktree /home/user/work/sq-old if you need the old
  history checked out (create it with git worktree add --detach at 57248f7c and link .venv the same way), and scratch
  files under /tmp/claude-0/s/887869910331/scratchpad/squash/. Never touch /home/user/hello-world,
  /home/user/work/w12-int, /home/user/work/w12-gate or /home/user/work/w3-*. Never git stash. Never push.
- PostgreSQL: postgres://erp:erp@localhost:5432/<db> (PGPASSWORD=erp for psql/pg_dump). Only create or drop databases
  whose names start with sq_. Never touch erp, erp2, erp3, erp9, erp_dev or any test_* database: gate lanes use them.
- Prefix every migrate or test command with nice -n 19; test runs use --parallel 1 or 2. If the file
  /home/user/work/GATE_RUNNING exists, start no test run or migrate until it is gone (check every 9 minutes).
- Do not hide the output of a command whose failure matters. Read numbers off the output; never type one from memory.
- Reports go in /home/user/work/reports/.
`

const SURVEY_OPS = CONTEXT + `
YOUR PART (read-only survey; change no file in the repository): every special operation in the old history.
For every migration file containing RunPython, RunSQL, a custom Operation subclass, a raw cursor or
schema_editor.execute, a vendor check, AddIndex with opclasses / GinIndex / functional index, CreateExtension /
TrigramExtension, or an import of a non-migration module, read it in full and classify each such operation as exactly
one of:
- CARRY-SCHEMA: makes a database object the autodetector cannot regenerate from the models (extension, function,
  trigger, role, grant, index created outside Meta, ...). Give the exact source to carry, frozen (say plainly if it must
  keep calling a live helper such as ledger_log.create and why), what it needs to exist first, and what it does on
  SQLite.
- CARRY-SEED: inserts rows a fresh database needs that nothing else creates (check management commands, post_migrate
  hooks, fixtures, load_demo, apps.py). Give the rows as frozen literals, or the exact frozen code.
- DROP-ROWFIX: only changes rows that already exist (backfill, seal plaintext, re-mark). Say why a fresh database ends
  with the same rows without it.
- CHECK: you cannot decide; state the question.
Also answer, with file:line evidence:
1. Are the trigram indexes in model Meta (so makemigrations regenerates them) or only in the migrations?
2. How does a table added AFTER web/0003 get its change-log trigger? (later migrations, post_migrate, an audit check?)
   What must the fresh history do so every product table has its trigger on PostgreSQL and nothing breaks on SQLite?
3. Which helpers in migrations packages (e.g. _holds_money.py) would still be used by anything after the squash?
4. Anything in the history that the models do not describe (db_table renames, db_comment, raw constraints, sequences
  restarted, collations) that a fresh makemigrations would lose.
Write the full table to /home/user/work/reports/sq-survey-ops.md (one row per operation: app, migration, op index,
class, reason, carry source or literal) and return the structured summary.`

const SURVEY_REFS = CONTEXT + `
YOUR PART (read-only survey; change no file in the repository): the migration-tagged tests and every reference to the
history outside migration files.
1. Every test decorated @tag("migration") (58 decorations, about 43 files across accounting, assets, core, gst, hr,
   inventory, manufacturing, purchasing, sales, web). For each class: what it proves; whether it exercises a specific
   historical step (MigrationExecutor / migrate targets / migrate_from / named migrations) and so goes away with the
   step, or proves something that survives the squash (the history reaches the models, triggers or roles exist, seeds
   exist, reversibility, numbering counters carried across years, ...) and so must be kept, rewritten against the fresh
   history, or retagged. Also list any test NOT tagged migration that names a migration, imports from
   apps.*.migrations, or uses MigrationExecutor.
2. Every reference to the history outside migration files: scripts/gate/* (migneeded.py, migcount.py, lane.sh's mig
   section, tests_migneeded.py, tests_lane.py, names.py, structcheck.py, depsaudit.py, failgroups.py),
   apps/core/management/commands/audit_invariants.py (any check reading migration files or the graph), other
   management commands (backup, restore, export, stage-0 import, anything calling showmigrations or the recorder),
   deploy/ (entrypoint, Dockerfile), RUNBOOK.md, CLAUDE.md, docs/*.md, .github/workflows, frontend.
   For each: what it does with the history, and what must change after a squash.
3. Propose what the gate's mig lane should run after the squash so it still proves something real (for example: a fresh
   PostgreSQL database built from the history matches the models and has its triggers, roles and seed rows; and the
   step tests of any migration added after the squash).
Write /home/user/work/reports/sq-survey-refs.md and return the structured summary.`

const SURVEY_SCHEMA = {
  type: 'object',
  properties: {
    report_path: { type: 'string' },
    summary: { type: 'string' },
    counts: { type: 'object' },
    open_questions: { type: 'array', items: { type: 'string' } },
  },
  required: ['report_path', 'summary', 'open_questions'],
}

phase('Survey')
const [ops, refs] = await parallel([
  () => agent(SURVEY_OPS, { label: 'survey:special-operations', phase: 'Survey', schema: SURVEY_SCHEMA }),
  () => agent(SURVEY_REFS, { label: 'survey:tests-and-references', phase: 'Survey', schema: SURVEY_SCHEMA }),
])
if (!ops || !refs) {
  return { stopped: 'a survey agent returned nothing', ops, refs }
}
log('Surveys done: ' + ops.report_path + ', ' + refs.report_path)

const REHEARSE = CONTEXT + `
YOUR PART: do the rehearsal squash in /home/user/work/sq-rehearsal and prove it.
Read both surveys first: ${ops.report_path} and ${refs.report_path}.
Survey summaries: ${JSON.stringify(ops.summary)} || ${JSON.stringify(refs.summary)}
Open questions they left: ${JSON.stringify([...(ops.open_questions || []), ...(refs.open_questions || [])])}
Answer each open question from the code before acting on it.

DECISIONS ALREADY MADE (follow them; if one cannot work, say why with evidence and use the nearest that does):
1. Each app's history becomes fresh migrations generated by makemigrations from the current models after the old files
   are removed. Accept the autodetector's split where cross-app foreign keys force one. Names start 0001_squashed_2026
   (then e.g. 0002_squashed_2026_links); never reuse an old migration's name. Carried operations go in a final
   migration per app (e.g. 00NN_squashed_2026_special) depending on whatever tables they need; the change log's goes
   wherever it must run last.
2. Database already at the last pre-squash commit must continue with nothing re-run: use replaces. Work out Django
   5.2's loader rules for replaces when an app's fresh history is more than one migration (read
   django/db/migrations/loader.py and graph.py in the venv), choose a scheme that is correct, and prove it in (c).
3. scripts/squash_migrations.py, re-runnable on a clean checkout of any later tip:
   - loads scripts/squash_classified.py, a table mapping every (app, old migration name, operation index) of every
     special operation to carry-schema / carry-seed / drop with a one-line reason, and holding the frozen source of
     every carried operation;
   - FAILS, listing them, if the old history has any special operation not in the table (so wave 3's are caught);
   - deletes the old migration files and any migrations-package helper nothing uses any more;
   - runs makemigrations to write the fresh ones under the new names, adds replaces, writes the carried-operation
     migrations;
   - prints a summary of what it did.
4. Update, in the same rehearsal: the migration-tagged tests (delete step tests that go with their steps; keep or
   rewrite survivors as the refs survey says); add or keep one migration-tagged test proving that a fresh database
   built from the history has the models' schema plus its triggers, roles and seed rows on PostgreSQL; the gate scripts
   (lane.sh mig section, migneeded.py, migcount.py and their tests); any audit_invariants check that reads the history;
   CLAUDE.md lines on migration test counts and costs; RUNBOOK.md (a database built before the squash first reaches the
   last pre-squash commit, then the squash migrates nothing); docs/RISKS.md: remove row O879, which this fixes.

PROVE, and report every number as printed:
(a) Schema on PostgreSQL: sq_old built with the OLD history (worktree /home/user/work/sq-old at 57248f7c, detached)
    and sq_new built with the NEW history, each with manage.py migrate from nothing. If the change log needs the
    two-role setup to create its roles and grants, build both that way (find how; the test lanes use one role) and also
    one way. Compare pg_dump --schema-only normalised only for column order and comments. Every remaining difference is
    fixed or explained with evidence. Cover tables, columns, types, defaults, nullability, constraints (check, unique,
    partial unique, FK incl. deferrable), indexes incl. trigram and partial, triggers, functions, roles, grants,
    sequences, extensions.
(b) Rows: every table's rows in sq_old and sq_new after migrate, django_migrations excluded: identical or explained.
(c) replaces: copy sq_old (CREATE DATABASE sq_old_copy TEMPLATE sq_old), point the NEW code at it: migrate applies
    nothing, showmigrations shows every fresh migration applied, migrate --check and makemigrations --check are clean.
(d) SQLite: migrate from nothing with the new history works; seed rows equal an old-history SQLite build.
(e) Time: migrate from nothing, old vs new, on PostgreSQL; and how long the test database creation takes in a
    one-test run, old vs new.
(f) The classification's failure: on a scratch copy add a fake RunPython migration and show the script refuses.
Then run: python3 -m unittest scripts/gate/tests_migneeded.py scripts/gate/tests_lane.py scripts/gate/tests_depsaudit.py;
PYTHONPATH=scripts/gate .venv/bin/python manage.py audit_invariants --settings=fastsettings (see how lane.sh runs it);
makemigrations --check; the remaining migration-tagged tests on PostgreSQL; and on SQLite, under nice,
PYTHONPATH=scripts/gate .venv/bin/python manage.py test apps.core apps.accounting apps.web --settings=fastsettings
--exclude-tag migration --parallel 2. Do not run the whole suite; the real gate will.
Commit in the rehearsal worktree, three commits (script and classification; the squash itself; tests, gate scripts and
docs), each with git -c user.name=Claude -c user.email=noreply@anthropic.com commit -F <file>, the message ending
"Gate: {GATE}", a blank line, then exactly:
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01XQiMmxK5wWbnQzkh2yM2yK
Lines at most 118 characters; no model name anywhere else. Write /home/user/work/reports/sq-rehearsal.md: what was
carried and dropped, each proof with its printed numbers, the timings, what the real squash after wave 3 must do,
anything unresolved.`

const REHEARSE_SCHEMA = {
  type: 'object',
  properties: {
    report_path: { type: 'string' },
    commits: { type: 'array', items: { type: 'string' } },
    proofs: {
      type: 'array',
      items: {
        type: 'object',
        properties: { name: { type: 'string' }, passed: { type: 'boolean' }, detail: { type: 'string' } },
        required: ['name', 'passed', 'detail'],
      },
    },
    timings: { type: 'string' },
    unresolved: { type: 'array', items: { type: 'string' } },
  },
  required: ['report_path', 'commits', 'proofs', 'unresolved'],
}

phase('Rehearse')
const RESUME_NOTE = `\n\nRESUMING: the rehearsal agent before you was STOPPED BY A USAGE LIMIT part way through, at about 18:43 UTC on 26 December, and the machine restarted at 20:37 UTC, so none of its processes is running and any migrate, schema dump or test it had running did not finish. Its two commits are in git log 57248f7c..HEAD in /home/user/work/sq-rehearsal (the script and classification; the 21 fresh migrations), its uncommitted edits (the third commit: tests, gate scripts, docs, about 67 files) are in git status, and its draft report is /home/user/work/reports/sq-rehearsal.md. Read them, finish them and commit them; do not start over and do not throw them away. sq_* databases it made may be half-built: drop and rebuild any whose build you did not see finish. PostgreSQL was restarted with the machine and is up.`
const rehearsal = await agent(REHEARSE + RESUME_NOTE, { label: 'rehearse:squash', phase: 'Rehearse', schema: REHEARSE_SCHEMA })
if (!rehearsal) return { stopped: 'the rehearsal agent returned nothing', ops, refs }
log('Rehearsal: ' + rehearsal.proofs.map(p => p.name + (p.passed ? ' ok' : ' FAILED')).join('; '))

const REVIEW = CONTEXT + `
YOUR PART: an independent review that tries to BREAK a rehearsal squash. Do not fix anything; change no file in the
repository (scratch databases named sq_rv_* and scratch files are fine).
The rehearsal is committed in /home/user/work/sq-rehearsal on top of 57248f7c (git log 57248f7c..HEAD). Its report
is ${rehearsal.report_path}; the surveys are ${ops.report_path} and ${refs.report_path}. Do not take their conclusions
on trust: re-derive.
Hunt for, at least:
- schema the fresh history builds differently from the old one: redo the PostgreSQL comparison yourself with your own
  normalisation (build sq_rv_old from a detached checkout of 57248f7c and sq_rv_new from the rehearsal tip);
- seed rows lost or different; a trigger, role or grant missing (above all on a table added late in the old history),
  with one role and with the two-role setup; trigram or partial indexes missing; check constraints only the old
  history had;
- replaces wrong: a database at the old tip; a database built from nothing; migrate app zero and back; a migration
  added after the squash depending on a fresh one;
- SQLite behaving differently from PostgreSQL in the carried operations;
- a deleted test that protected a fact that survives the squash; a kept test that now proves nothing;
- gate scripts, audit_invariants, registercheck, migcount or docs still naming deleted migrations or assuming the old
  history (grep every old migration name that remains anywhere outside migrations);
- the classification failing to fire (add a fake RunPython or RunSQL migration on a scratch copy and run the script);
- carried operations importing live code that can drift from what they must do; anything that would break when the
  script is re-run on a tree with wave 3's extra migrations;
- the RISKS row O879 handling, CLAUDE.md and RUNBOOK wording.
Return each finding with severity (blocker / should-fix / note), the evidence (commands and printed output), and the
fix you would make.`

const REVIEW_SCHEMA = {
  type: 'object',
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          severity: { type: 'string', enum: ['blocker', 'should-fix', 'note'] },
          claim: { type: 'string' },
          evidence: { type: 'string' },
          fix: { type: 'string' },
        },
        required: ['id', 'severity', 'claim', 'evidence', 'fix'],
      },
    },
    checked_and_sound: { type: 'array', items: { type: 'string' } },
  },
  required: ['findings', 'checked_and_sound'],
}

phase('Review')
const REVIEW_RESUME_NOTE = `\n\nA reviewer before you was STOPPED BY A USAGE LIMIT part way through, at about 00:30 UTC on 27 December, after about an hour of work, and the machine restarted at 02:37 UTC, so no process of theirs is running and no test or migrate they had running finished. They worked in /home/user/work/sq-rehearsal and /home/user/work/sq-old and made PostgreSQL databases named sq_rv_*; any of those may be half-built, so drop and rebuild a sq_rv_* database before trusting it. Reuse any probe script they left that you have read; re-run it rather than trust a result you have not seen. Touch no database not named sq_*.`
const review = await agent(REVIEW + REVIEW_RESUME_NOTE, { label: 'review:break-the-squash', phase: 'Review', schema: REVIEW_SCHEMA })
if (!review) return { stopped: 'the review agent returned nothing', rehearsal }
const actionable = review.findings.filter(f => f.severity !== 'note')
log('Review: ' + review.findings.length + ' findings, ' + actionable.length + ' blocker or should-fix')

const CORRECT = CONTEXT + `
YOUR PART: correct the rehearsal squash in /home/user/work/sq-rehearsal after an independent review.
Rehearsal report: ${rehearsal.report_path}. Review findings (verify each yourself before acting; a finding can be
wrong, and if it is, say why with evidence):
${JSON.stringify(review.findings, null, 1)}
Fix every confirmed blocker and should-fix; take notes where cheap and correct. Re-run every proof the fixes touch
(schema and rows comparison on PostgreSQL, replaces, SQLite, the classification failure), the gate script tests,
audit_invariants, makemigrations --check, the migration-tagged tests on PostgreSQL, and the SQLite sanity run named in
the report. Commit the fixes in the rehearsal worktree in the same commit format the rehearsal used (separate commits
are fine). Append a "Corrections" section to ${rehearsal.report_path} with each finding: fixed (how), or refuted (why),
and the re-run proofs with printed numbers. Finish with a short "Running it after wave 3" section: the exact steps and
commands for the real squash on the integrated tree.`

const CORRECT_SCHEMA = {
  type: 'object',
  properties: {
    fixed: { type: 'array', items: { type: 'string' } },
    refuted: { type: 'array', items: { type: 'string' } },
    not_fixed: { type: 'array', items: { type: 'string' } },
    proofs: {
      type: 'array',
      items: {
        type: 'object',
        properties: { name: { type: 'string' }, passed: { type: 'boolean' }, detail: { type: 'string' } },
        required: ['name', 'passed', 'detail'],
      },
    },
    commits: { type: 'array', items: { type: 'string' } },
    report_path: { type: 'string' },
  },
  required: ['fixed', 'refuted', 'not_fixed', 'proofs', 'commits', 'report_path'],
}

phase('Correct')
const corrected = actionable.length || review.findings.length
  ? await agent(CORRECT, { label: 'correct:squash', phase: 'Correct', schema: CORRECT_SCHEMA })
  : null
return { surveys: { ops, refs }, rehearsal, review, corrected }
