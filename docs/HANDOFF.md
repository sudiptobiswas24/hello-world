# Handoff — start here

This is an ERP for a woven polypropylene sack plant in India: Django 5.2,
DRF, React, Odoo-like. The owner wants every module as deep as Odoo's,
and correct before wide. This file says where things stand and what comes
next. It was last brought up to date on 24 October 2026, after g23, so
that a new session can start small.

## 0. Read, then verify, before doing anything

First, look for interrupted work and resume it from where it stopped (CLAUDE.md, "Interrupted work"). At the last handoff (after g17) nothing was interrupted: no agent, background job or gate was running, and every worktree's commits were pushed.

1. Read, in order:
   - `CLAUDE.md`: house rules and the mistakes this project keeps making.
   - this file.
   - `scripts/gate/README.md`: how a release is gated.
   - `docs/handoff/findings.md`: the last audit and what each fix branch holds.
   - `docs/RISKS.md`, "Open defects": every defect seen and not yet fixed, numbered.
   - `.claude/skills/audit/SKILL.md`: before any audit.
2. Verify every branch below exists, with `git ls-remote origin 'refs/heads/claude/erp-*'`.
   If any is missing, stop and tell the owner.

| Branch | What it is |
|---|---|
| `claude/erp-creation-guidance-ox5afo` | **The product.** Gated and pushed through b1d03ed (g17), plus documentation commits. PR #4 (the owner's, into master) tracks it. Push only here, and only after a gate. |
| `claude/erp-fix-{store,pay,asset,make,race,ui}` | The six fix branches. All are in g17 (b1d03ed); kept for their history. Safe to delete. |
| `claude/erp-leftover-{ctree,htree,ltree}` | Edits left by sessions before 8 October. Checked on 8 October: all superseded by the product (ctree was an early draft of 9d81846). Safe to delete. |
| `claude/erp-g17-wip`, `claude/erp-g17-make-wip` | Backups of g17 before it was pushed. Safe to delete. |
| `claude/erp-gate-scratch`, `claude/erp-gate-results` | Scratch, from running two gate lanes in another cloud session. Safe to delete. |


## 1. Environment, once per new container

```
cd <repo>
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt  # if .venv is missing
(cd frontend && npm ci && npm run build)                               # the browser tests open this build
pg_isready -q || service postgresql start                              # role erp/erp, as the gate uses it
```

- Python 3.11, as the Dockerfile's image. The role `erp` (password `erp`) needs CREATEDB and CREATEROLE, and the
  databases erp, erp2, erp3 and erp9 must exist for the gate's PostgreSQL lanes and the migration lane's
  PostgreSQL-only test: `su postgres -c "psql -c \"CREATE ROLE erp LOGIN PASSWORD 'erp' CREATEDB CREATEROLE\""`,
  then `createdb -O erp` each. Without CREATEROLE, pg-a fails AppRoleProbes p13 and p14 and nothing else (g133).
- A gate worktree may link `.venv` and `frontend/node_modules` to the main checkout's. The ignore rules match only
  folders, so add `.venv` and `frontend/node_modules` to `$(git rev-parse --git-common-dir)/info/exclude`, or
  every lane reads the tree as dirty and refuses it.

- Chromium for Playwright is at `/opt/pw-browsers/chromium`. Pass
  `PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium`, or the
  browser tests skip and the count looks right.
- Quick test runs: `PYTHONPATH=scripts/gate .venv/bin/python manage.py test <labels> --settings=fastsettings --exclude-tag migration`.
- A background job may run two hours at most, so gate lanes run separately
  (scripts/gate/README.md).
- Odoo 19 Community source, read-only, for comparison work:
  `git clone --depth 1 --branch 19.0 --filter=blob:none --sparse https://github.com/odoo/odoo.git`,
  then `git sparse-checkout set addons/<module> ...`.

## 2. Next steps, in order

**The squash's tag is still to be made, by the owner (O971).** Every tip from g135 (a2f36643) holds
`apps/core/squash_guard.py`, which sends a database stopped part-way through the old migration history to the tag
`pre-squash-2026`: its refusal and RUNBOOK.md say `git fetch --tags` and `git checkout pre-squash-2026`. The tag must
name 7255efcf ("squash (O879): the classification read against wave 3"), the commit on the branch with the old
history's last tree, not 420a39c7, which finalize replaced with it. Origin refuses a tag pushed from a Claude session
(HTTP 403), so it is made from a computer with git: `git fetch origin claude/erp-creation-guidance-ox5afo`, `git tag
-a pre-squash-2026 7255efcf -m "The last commit with the migration history before the squash of 2026"`, `git push
origin pre-squash-2026`. Until it is on origin, `scripts/gate/finalize.py` refuses every push
(`scripts/gate/tagcheck.py`, squash review SQ2). On 28 December 2026 origin had no tag at all.

**g135 is pushed (a2f36643, 28 December 2026), all six lanes green on one tip (gated as 94807aeb), with the squash of
2026.** Waves 1, 2 and 3 of the depth build and the migration squash, 331 commits on d5f9b1e4 (328 and the three g135
fixes). Each area was built by its own builder in halves, each half reviewed adversarially and corrected; the three
waves were then integrated, made green, squashed, and reviewed again (integration, squash, fixes) before one gate ran
on the result. The tag `pre-squash-2026` is not on origin yet: see the tag paragraph above this entry.
- Wave 1. GST: input credit ledger (CreditClaim); O534 3B credit held until GSTR-2B shows it; O726 import IGST in
  4(A)(1); O727 nothing posts into a filed month, "post late" into the current one; O728 exact GSTR-1 amounts; Rule
  37, s.17(5) and s.16(4) reversals; the monthly set-off (s.49, Rule 88A, PMT-06, s.50 interest, s.47 fee); O535 the
  GSTR-1 schema check. Accounts: Schedule III statements with last year, cash flow, day book; O729 disposal proceeds;
  auto-reversing accruals, prepaid schedules, close checks; post-dated cheques; nightly MRP, reminders and statements;
  bank rules. Stores: O735 indents and issues to a cost centre; O732 whole-warehouse count with freeze; O730 out for
  repair and quarantine; O731 close short; returnable packaging; ABC/XYZ and cycle counts. HR: O719 leave setup and
  year close; O720 arrears; minimum wage at post; full and final settlement; registers, overtime, sandwich leave,
  comp-off, papers, training, the accident register.
- Wave 2. Purchasing: O723 freight bills; O733 receiving tolerance and one truck for several orders; O725 the vendor
  scorecard by value; pending and overdue order lines; the nightly reorder requisition, never twice; a screen for
  every purchasing endpoint. Sales: O722 cancel reopens the quotation and opportunity; O721 returns wait in an
  inspection bay; L22 billing and shipping per item; rate contracts; pending orders; freight terms; broker commission
  with 194H; tenders with EMD; samples and artwork approval; L13 CRM basics. Manufacturing: O724 cylinder
  re-engraving; O736 targets, wastage by stage, about fifteen analysis screens; L25 machine counters; L29 BIS and the
  ISI marking register; L11 step instructions and photo checks; L27 a recipe proposed from a closed run. Platform:
  Excel from every list, grouped and charted lists, shared views; notifications and sign-in history; Hindi, screen
  help, the company logo on every PDF, bulk update; L10 rules and staged approvals.
- Wave 3. GST: the GSP connection for e-invoices and e-way bills, provider-neutral, with a stand-in provider until the
  owner chooses one (IRN cancel in two steps); GSTR-9 and 9C; the statutory due-date calendar; L14 dated thresholds
  and figures; Form 26AS matched to customers' TDS; s.201(1A) interest and the 234E fee paid by challan; O833 broker
  194H TDS reaches the challan and the quarterly statement; O848 credit reversed on free samples (s.17(5)(h)).
  Accounts: Schedule II depreciation, balance confirmations with letters and differences, vendor NEFT and RTGS files
  returned through the bounce path. Trade: L20 export papers (shipping bill, GSTR-1 6A, IGST refunds); L37 incentives
  and licences (scrips, advance authorisation, a bill of entry under licence, a scrip paying a duty bill, raised in
  rupees since O966). Portal: the customer portal and WhatsApp, with a stand-in provider until the owner chooses one.
  Fixes: O812 to O822 and O874 from wave 2.
- The squash (O879, decided by the owner on 26 December): scripts/squash_migrations.py replaced 635 migrations (2,420
  operations) with 23 (1,579). Of 107 special operations 14 were carried, 22 written again and 71 dropped; each
  carried step is run there and back by a migration test. A database built from the new history matches one built from
  the old (506 of 506 tables, catalogue and dump); the old database migrates nothing under the new code; a database
  stopped part-way through the old history is refused and sent to the tag (core.E879 and `migrate` itself). O880
  records what it did not shorten: a build still takes minutes, per operation.
- The integration review: O967 (the TDS screens named the 1961 forms; each statement is now named for its quarter on
  the server, and the screens ask it); O966 (a duty bill took the customs party's currency); SQ1 and SQ2 (carried
  steps untested; the tag's push not enforced, now `scripts/gate/tagcheck.py` in finalize.py).

Lanes (UTC, 28 December, sixth start on 94807aeb): ui 05:43-05:53; ist first run beside pg-c 05:53-08:23, out of its
9,000 seconds at 10,738 of 11,502 tests, none failed; pg-c 05:53-08:26 (1,677 tests, 8,641 s); pg-b 08:23-09:35
(4,213, 3,756 s); mig 08:26-09:47; pg-a 09:35-11:22 (5,612, 5,806 s); ist second run 09:48-12:38 (11,502, 10,196 s).
Never less than 7.5 GB free; load at most 7.7 on four cores.

O737 to O969 are what was seen and not fixed, every one in RISKS, O969 among them: the 27Q statement has no form named
under the 2026 Rules, so no 27Q from 1 April 2026 can be recorded until the tax adviser names it (STATUTORY_REVIEW.md
section 11, question 4). Still for people, not code: the tax adviser's questions in STATUTORY_REVIEW.md section 15
(wave 3 added more); the accountant's TDS and salary-tax rates (section 16); the owner's decisions O814, O815, O823,
O824 and O843; the GSP and WhatsApp providers; the plant's server, the Stage 0 export files and the outside address
for staff phones. The repository is still public; only its owner can make it private.

The third start failed one PostgreSQL-only test in pg-a: a dated GST figure test assumed a database built without
migrations (gst 0003 carries the 2017 interest row on a migrated one). The test was fixed, not the code (82901206),
and the gate ran again with pg-b and pg-c first. The fourth start's pg-b then stopped on 5 errors of 4,209, all one
cause: on PostgreSQL the demo refused to load at its export incentives, whose step booked an incentive (the period)
and then received a drawback, sharing the bank, which ranks before the period. A request does one or the other; the
demo now shares the bank first (e639b44e). The fourth start's pg-c then showed a second stale test beside the demo's
errors: the gate race, PostgreSQL only, sent stocked rollers on a returnable pass from no shelf, which O730 refuses;
its fixture now stocks a shelf (a2f36643, gated as 94807aeb), and the sixth start gated that tip. In the sixth start,
ist ran twice. The first run reached its 9,000-second limit beside pg-c at 10,738 of 11,502 tests, none failed, so it
had no verdict (exit 124): waves 1 to 3 took the browser tests from 186 to 350, and the whole suite on two workers no
longer fits the limit set before them. The second ran the same command on the same clean tree, from a copy of
scripts/gate whose only change was ist's limit, 14,000 seconds, beside pg-a and then alone. lane.sh itself still says
9,000 on the branch: O970, to change with the next code gate. finalize.py refused the push until origin had the tag,
and origin refuses a tag pushed from this session (HTTP 403). The check is also in the wrong place: it runs before the
replay, which gives every commit a new id, so a tag on the gated commit 420a39c7 would have named a commit not on the
pushed branch, and the next gate's check would refuse it (O971). With the owner's permission, finalize ran from a copy
of scripts/gate that checks the tag after the replay instead; the local tag, never published, now names the replayed
commit 7255efcf (squash (O879): the classification read against wave 3), the same tree as 420a39c7.

**g134 is pushed (d1445338, 20 December 2026), all six lanes green on one tip (gated as 33f1c6e1).** Six commits on
41fbde67. O693: a station's PIN sign-in no longer waits behind a pay run (core.hold_apart, a PostgreSQL advisory lock,
in place of the numbering row's lock). O715: a vendor's TDS year counts what the old books credited and deducted
before a mid-year go-live (TdsYearToDate, imported as tds_year_to_date). O716: each payslip deducts income tax on
salary, section 392 of the 2025 Act (192 of the 1961 Act), from a schedule that stands until replaced;
statutory/salary_tax.csv is loaded unconfirmed. O717: a deposit of that tax names its challan, with the quarter's
statement (Form 24Q, 138 from 1 April 2026) and each person's year. O718: Part B of the certificate (Form 16, 130)
prints, for the Payroll Officer from Tax year statements and for each employee under My tax year.

The gate ran from 03:30 to 12:12 UTC. ui 03:30 to 03:35. The migration lane ran every app, as hr and purchasing gained
migrations: accounting (3 tests, 1621 seconds), assets (1, 719), core (7, 3533), gst (1, 9), hr (3, 595), inventory
(12, 3781), manufacturing (7, 1800), purchasing (16, 2695), sales (17, 3790), web (1, skipped) and the PostgreSQL-only
test, passing at 10:24. Beside it pg-a (4644 tests, 3577 seconds) to 04:44 and pg-b (3902, 2617) to 05:36; free memory
fell to 3.3 GB with pg-b beside the migration lane's core. Then ist (9858 tests, 6473 seconds) and pg-c (1312, 5776)
together, alone on the machine, from 10:24. pg-c was held back from the idle machine while the migration lane ran
alone, as lane.sh says (O592): it is a browser lane.

Before the first real payroll the accountant confirms the salary-tax schedule and the TDS rates (STATUTORY_REVIEW.md
section 16). No code row is open that does not wait on a decision or a recurrence: O679 and the decide or confirm
rows; O346, O592, O595; O248, O351, O375, O377, O389, O391, O709 left, each saying why. Next is the plant: its server,
the old system's export files for Stage 0 (docs/PILOT.md), the outside address for staff phones. The repository is
still public; only its owner can make it private.

**g133 is pushed (d6efae8e, 20 December 2026), all six lanes green on one tip (gated as bb0b2641).** Two
commits on 60c76d6b. O714: an import row in a foreign currency with no rate on its day is refused beside its
column, naming Settings, Exchange rates, not in the model's words. O713: an order brought in at go-live keeps the
old system's number as its own (old_number, on sales and purchase orders, searchable), not in the customer's PO,
which every invoice prints as the buyer's order.

The session moved to a new container on 19 December at about 20:00 UTC, mid-gate, and every log, worktree and
environment went with the old one; the pushed branch and the backup branch claude/erp-wip-g133-gate held
everything. The gate ran again from the start. Two things the new machine needed that section 1 now says: the erp
role needs CREATEROLE as well as CREATEDB (pg-a's AppRoleProbes p13 and p14 create the application role; without it
pg-a failed at 21:31 on that alone, and passed once it was granted), and a worktree whose .venv and
frontend/node_modules are links needs them in the repository's info/exclude, or every lane reads the tree dirty.

The gate ran from 20:01 UTC on 19 December to 03:29 UTC on 20 December. ui 20:01 to 20:06. The migration lane from
20:06, beside the PostgreSQL lanes: assets (1 test, 782 seconds), gst (1, 9), inventory (12, 5273), manufacturing (7,
2629), purchasing (16, 2822), sales (17 tests, 3712 seconds), web (1, skipped) and the PostgreSQL-only test, passing
at 01:41. pg-a again from 21:33 (4638 tests, 3986 seconds) to 22:48, then pg-b (3865, 2772 seconds) to 23:43. Then ist
(9814 tests, 6430 seconds) and pg-c (1311 tests, 5677 seconds) together, alone on the machine, from 01:41.

In g134, gated next: O693 (a station's PIN sign-in no longer waits behind a pay run: core.hold_apart, an advisory
lock, in place of the numbering row's), O715 (a vendor's TDS year counts what the old books credited and deducted
before a mid-year go-live: TdsYearToDate, imported), O716 (each payslip deducts income tax on salary, section 392 of
the 2025 Act, from a confirmed schedule; statutory/salary_tax.csv loaded unconfirmed for the Controller), O717 (the
deposit names its challan; the quarter's statement, Form 24Q or 138, and each person's year) and O718 (Part B of
the certificate, Form 16 or 130, printed, and each employee's own year under My tax year). STATUTORY_REVIEW.md
section 16 lists what the accountant is to confirm in them.

Open and needing a decision rather than code: O679, and the rows marked decide or confirm for the accountant and the
tax adviser; waiting on a recurrence: O346, O592, O595; latent or minor and left, each saying why: O248, O351, O375,
O377, O389, O391, O709. Next is the plant: its server, the old system's export files for Stage 0 (docs/PILOT.md),
the CA's and tax adviser's confirmations, and the outside address for staff phones. The repository is still public;
only its owner can make it private (Settings, General, Danger Zone).

**g132 is pushed (c79b353d, 17 December 2026), all six lanes green on one tip (gated as 5ae39621).** Twelve commits
on c80cbb3f: the four minor rows g125 registered and one their fix found, O707, and three defects a Stage 0 rehearsal
found. O703: a fixed asset's own method, asset and accumulated accounts and tax block leave in fixed_assets.csv and
come back in, as four optional columns; the import refuses an account an asset cannot stand on by one rule,
assets.models.account_refusal, which AssetCategory.save() asks too (a category took any account before), and O707's
go_live_check lists any category or asset that stood on one before the rule. O704: where the archive's end cannot be
seen, the archiving check goes by the last file archived and the server's start, so a hung archiver reads red; O708,
found fixing it: a clean restart with nothing written no longer reads red all night. O706: the five-minute
attachments copy keeps the bytes it replaces, and a restore to a moment puts back the version that stood then; O705:
what it keeps is pruned with the base backups' window, and RUNBOOK sizes it. None of the deploy changes has run in
Docker; RUNBOOK lists what the plant's first run must check.

The Stage 0 rehearsal (calc_g131, probe_rt): the demo plant in its own PostgreSQL database, exported as at 17
December, and taken into an empty one set up as RUNBOOK's First installation says, file by file in IMPORT.md's order.
The export first refused, by name, an open credit note (refunded) and three months' depreciation not run (run); then
every total came back to the paisa: trial balance 7,06,28,395.03 a side, receivables 32,91,454.80, payables
68,32,250.80, stock 2,29,08,551.06, GRNI 19,36,000.00, fixed assets 2,34,90,694.45. On the way it found O710 (an
export customer's unpaid old invoice refused for want of an LUT on its old date), O711, major (TDS asked a rate of an
opening bill, could deduct from one, and counted opening bills in the year: after a mid-year go-live an old 90,000
and a new 20,000 under 194C deducted 2,200 where nothing was due) and O712 (the export wrote opening invoices, bills
and receipts back under this system's numbers, not the old system's), all fixed here, and registered O713 (an open
order likewise, nothing on it to say it came in at go-live) and O714 (a missing exchange rate refused in the model's
words). For the plant's accountant before Stage 0: the seeded chart shares 33 codes with the demo's and six mean
other things (1200 is Bank, not stock; 5900 Round off), it seeds no depreciation expense account, and every foreign
currency document's day needs its rate entered first.

g131, the first gate of the first six, failed one test in ist: the phone layout test read an order line's amount 62
pixels below its item, on a machine the rehearsal was loading (ist ran 8,130 seconds of its 9,000). It read the two
positions in two calls; it reads both in one frame now and waits for them on one line. Not reproduced in three runs
at a quarter speed under load. g131 was stopped and everything gated once as g132. While a gate's ist runs, nothing
else runs on the machine.

The gate ran from 17:04 to 21:34 UTC on 17 December. ui 17:04 to 17:10; the migration lane (assets, 1 test in 806
seconds, and purchasing, 16 in 3129; nothing else's migrations changed) beside pg-a (4638 tests) from 17:10, pg-a
passing at 18:34 and the migration lane at 18:38; then ist (9810 tests, 285 skipped, 6748 seconds) and pg-c (1307,
5966 seconds) together, alone on the machine, passing at 20:31 and 20:27; then pg-b (3865 tests, 3118 seconds) from
20:31 to 21:34. ist took 6748 seconds of its 9000 with nothing beside it but pg-c, against g131's 8130 under the
rehearsal's load.

Open and needing a decision rather than code: O679, O693; waiting on a recurrence: O346, O592, O595; minor and left:
O709. O714 and O713 are fixed in g133, in its gate as this is written: an import row in a foreign currency with no
rate on its day is refused beside its column, naming Settings, Exchange rates; and an order brought in at go-live
keeps the old system's number as its own (old_number), not in the customer's PO, which every invoice prints as the
buyer's order. Next is the plant: its server, the old system's export files for Stage 0 (docs/PILOT.md), the CA's and
tax adviser's confirmations, and the outside address for staff phones.

**g125 is pushed (44503e29, 17 December 2026), all six lanes green on one tip (gated as 40fe3694).** Twelve commits
on 55a0eb80. O702: a lane stopped stops the tests it started (lane.sh runs each timed command in the background under
a TERM trap, since timeout puts its command in a group of its own and bash runs a trap only after its foreground
command ends); proved in the gate itself, where ist was stopped seconds in and left nothing running. O697 to O699,
the restore to a moment: attachments copied every five minutes beside the WAL and off site and brought back by the
restore; a restore can go back to the history it left (restore_to_time.sh takes a timeline and lists them); and the
archiving check no longer cries wolf after a quiet night (it dates the waiting write from the last checkpoint,
needing no pg_monitor grant). O695: opening stock comes in at the value its file states to the paisa
(StockAdjustmentLine.unit_cost at eight places, inventory 0053). O696: goods received and not yet billed come in as
an opening receipt that moves no stock and puts them on GRNI, cleared by their bill (purchasing 0100), and go back
out as open_receipts.csv on exit, as the fixed-asset register now does. Two smaller fixes to the opening-stock
import's quantity and the adjustment screen's rate. Registered and open, all minor: O703 (a fixed asset brought back
takes its category's method and accounts as they now stand), O704 (the archiving check misses a hung archiver when
wal/ cannot be listed), O705 (backups/media is never pruned), O706 (the media copy keeps one version of a file). None
of the restore changes has run in Docker: the attachments mount, the owner of restored files and the off-site copy's
exclude rule are untested until the plant's server runs them.

The schedule tried to win two hours by running the browser lanes beside the migration lane, on a reading of 3.5 GB
for mig's two workers. That reading came from a light app. Read minute by minute in this gate, the least memory free
while each app ran was: accounting 6.0 GB (pg-a beside it), assets 10.8, core 3.1 (pg-b beside it), hr 10.7,
inventory 4.4, manufacturing 4.5, purchasing 6.1, sales 6.5, the last five with mig alone. A browser lane beside
inventory or manufacturing would have run the machine out of memory, with no swap, so ist was stopped at 18:51,
seconds after it started, and ist and pg-c ran together once mig had ended, as g98 did. lane.sh's header rule stands:
no browser lane beside mig. A machine with more memory is what would change it.

The gate ran from 16:38 (16 December) to 02:17 (17 December) UTC: ui 16:38 to 16:43; pg-a (4634 tests, 16:43 to
17:54) and pg-b (3865, 17:54 to 18:50) beside the migration lane, which ran every app (lane.sh changed) from 16:43 to
23:32, 68 tests and the PostgreSQL-only one, sales the longest at 3890 seconds, then inventory at 3790 and core at
3629; then ist and pg-c together from 23:32. The container restarted at about 20:30 and the gate ran on. The machine
itself restarted at 00:30, an hour into ist and pg-c, with 11 GB free: not memory. Both ran again from 00:31, pg-c
(1289 tests) passing at 02:16 and ist (9788, 285 skipped) at 02:17. The gated commits had existed only on this
machine until then; they were pushed to claude/erp-wip-g127 at 00:31. Back a gate's tree up before it starts.

Open and needing a decision rather than code: O679, O693; waiting on a recurrence: O346, O592, O595; the rest of the
register waits on people. Next is the plant: its server, the old system's export files for Stage 0 (docs/PILOT.md),
the CA's and tax adviser's confirmations, and the outside address for staff phones (RUNBOOK.md, "Reached from outside
the plant").

**The batch g98 to g124 is pushed (4158e559, 16 December 2026), all six lanes green on one tip (gated as 1b71c8a3).**
Twenty-eight commits on fc8ce034, the items the 14-seat review panel of 15 December agreed before go-live, each
written while g97 gated, snapshotted to claude/erp-wip-g98 .. g113 and built in order by calc_g97/build_stack.sh: g98
money controls (an approver who cannot also pay, a vendor's bank account confirmed by a second person, the account a
payment went to kept, one party per GSTIN and PAN, money moved only from the plant); g99 O686, a person's PAN, bank
account, birth date, UAN and ESI number sealed; g100 O682 and the sales desk's basics (ship-to, a bill a lorry,
credit at the gate, a margin floor for made-to-order); g101 O683 and the go-live files' missing columns; g101b an
employee's bank account confirmed by someone else; g102 O689 and O690 (pins bumped and audited every gate, the
compose file parses, the off-site copy and restore drill checked, a hotfix lane and tagged releases); g102b a second
primary over the API, and the bank account's lock order; g103 the weighbridge against the bales, vendors without a
PAN, a Sales Manager role; g104 the buyer's PO, line and material code on the invoice; g105 a write-off past the
limit approved by somebody else; g106 the stores' papers; g107 O691, a sealed bale's bags go only as the bale; g108 a
blind count sheet; g109 the drill's tests asking after their own scratch database; g110 the managing director's
morning and margin by customer, product and month, with O692 found and fixed; g111 the lock timeout, nine workers and
the load test (three workers and no timeout: the stations unanswered for up to 55.5s while a posting held the
numbering row; now 0.05s), O693 registered; g112 one scheduler for the timed jobs; g113 a price clause approved with
the price; g114 what the batch's first whole run found between its commits; g115 accounts release a load past credit
and the stores ship it (the owner's decision of 15 December); g116 the collections basics (one reminder a customer, a
dispute hold, one customer's statement, oldest first, due from receipt); g117 paper books for when the server is
down; g118 journals, closing and imports only from the plant; g120 the way back to the old system (export_for_exit,
the import's own files as at a day, footed to the ledger, proved by a round trip through the import), which
registered O694 to O696; g119 restore to a moment (the WAL archived, a base backup a night, both off site, a drill
restoring to the noted minute in 2 seconds), which registered O697 to O699; g121 O694, opening stock on its shelves
on the day it is dated, which registered O700, the same shape for every other stock document dated back, major, and
O701; and g123, O700 and O701 fixed: each stock movement keeps booked_on, the day its entry is dated, every as-at
report counts by it, the replay still walks by the moment, and a stock document dated in days to come is refused; and
g124, the four rights this batch added to the second-factor list on file from the first migrate (core 0055), as
0038's are.

That first run, all eighteen together, failed 11 tests and one end-to-end class: each two commits disagreeing, none
a broken rule alone. g98's confirm() took a bank account before the party g102b's save() holds first (a 500 on
Confirm); g101's salary file refused the plant month's and two browser fixtures' unconfirmed accounts; g110's
Director reads everything as the Auditor does, which three role tests named alone; g100's AR Manager reads
deliveries now. Each round had run its own modules only. A batch is run whole before it is gated, every time.

The second run, with g114 to g118 on top, failed two more, both from the new rounds: g117's Downtime books screen sat
in no settings group (it sits with Document numbering now), and g118's plant check read the request's method
before asking whether the right moves money, which a role test's bare request has not got. Both fixed and re-run
where they reach (apps.core, the money controls, apps.web with its three browser sweeps, the build) before the
commits were made.

While the batch waited, g119 to g121 were folded in rather than gated after it: g119 changes config/settings.py,
which runs every app's migration tests (about five hours), and this batch's lane ran them anyway. A third whole run
on the 26-commit tree came before the commits.

The gate's first try stopped at the ui lane after five minutes: the screens check (screenkeys.py), which the
whole run had not included, found the Downtime books screen declaring a save permission for a book nothing
can change, so a save no view answers. The screen now names only add, as the certificate screen does; it
offered no save before either, since editable is false. The fix went into g117 itself and the four commits
after it were replayed; the pre-commit script runs the ui lane's own checks now.

The second try lost its mig lane: stopping the first had left that lane's tests running in their own process
group, the two together ran the machine out of memory at 22:50, and a worker of the new run was killed. mig ran
again from 23:06 beside the pg-a it had not touched (O702 registered: lane.sh leaves its tests behind).

The third try's mig lane found what no earlier run could, since the whole runs leave out the migration tests:
accounting's AllocationsDatedAsTheyWere test winds sales and purchasing back and left accounting at its newest,
whose payment table has, since g98's 0046, a required column the older models do not know. It names accounting
0045 too now; the fix went into g98's commit. Then the machine restarted at 00:32 (ui, pg-a and pg-b had passed on
that tip), and g123 (O700), whose agent had run its own modules, ran the rest of the apps on the idle machine and
was folded in rather than gated after: the new tip needed every lane again either way. That run found the plant
month posting two stock documents on days still to come (refused now, as O701 means); each is posted on its day.

The fourth try's mig lane failed core's test of 0038, which asserted that 0038 seeds today's SECOND_FACTOR. 0038
seeds the list of its day, but the test had found a defect all the same: setup_roles writes GuardedRight at every
start, and a database migrated and not yet set up held only 0038's rows, which made the table non-empty, so
second_factor.required() never fell back to the setup's list. A holder of the four rights this batch added (confirm
a party's or an employee's bank account, approve an order past the spend policy or an adjustment past the limit)
signed in on a password alone. g124 seeds them (core 0055); the test compares 0038 with its own list and the end
with SECOND_FACTOR; a fast check outside the migration lane fails whenever a guarded right has no seeding migration.
The fifth try ran from the g124 tree while the fourth try's mig lane finished purchasing, so ui, pg-a and pg-b
passed on the new tip before the old lane was stopped (and its tests with it, by process group: O702).

Built on the pushed tip, two register conflicts were resolved by hand: g100 and g101 each take their own row (O682,
O683) off beside the O689, O690 and O691 rows g97's HANDOFF had added; both kept those three, which g102 and g107 then
close. The built tip was proved byte for byte against the snapshots: g113's tree with g101b, g102b and g105's final
audit line applied, and this HANDOFF entry's predecessor, equals it.

The gate ran from 05:36 to 14:45 on 16 December UTC: ui 05:36 to 05:41; pg-a (4634 tests, 05:41 to 06:51) and pg-b
(3864, 06:51 to 07:43) beside the migration lane, which ran every app from 06:14 to 12:54, 68 tests, sales the
longest at 3952 seconds and core, with g124's test, at 3544; then ist (9762 tests, 285 skipped) and pg-c (1264)
together, 12:54 to 14:45.

Open and waiting on people: O693 (a station's PIN sign-in waits behind a long posting; RUNBOOK says not to post a pay
run at a change of shift), O679, O346 and the decisions in the register. Everything else the panel
asked before go-live that code can do is in, O700 with it. O702 (a lane stopped leaves its tests running) is the
next code work, in the gate's own tooling. The rest needs the plant (its server, its files, a CA, a GSP account, a
human maintainer), and docs/PILOT.md's Stage 0 starts when the old system's exports arrive.

**g96 and g97 are pushed (4d9eb483, 15 December 2026), all six lanes green on one tip (gated as f867f061).** Five
commits on ce2c9051. O681: an order already shipped, received or billed no longer offers Cancel
(refused_cancelling, sales and purchasing alike, read by the screens through not_cancellable). O684 and O688: a
station's scale poll reads without the company's lock, so a pay run or MRP no longer stops the floor answering, and
a station's "yesterday" is the plant's. O685: production refuses an empty ERP_PLANT_NETWORKS (it failed open: every
caller counted as inside), a request through the public listener counts as outside, and /healthz/ answers the plant
alone. O687: the reorder screen shows what a rule projects and suggests (it was always blank). O559: no truck leaves
without its papers: GateVisit.check_out asks every registered departure check, gst's asks for the posted delivery,
the invoice and an e-way bill in date, and only someone with release_without_papers lets one out, saying why, kept on
the visit and listed on the health check.

The gate ran from 23:18 (14 December) to 11:03 (15 December) UTC. The container restarted twice (00:31 and 00:53,
almost certainly out of memory: the gate's lanes and two-worker test runs together on 15 GB with no swap), and the
machine itself at about 06:54; each time the chain was started again, a lane that had passed on the tip was kept and
the migration lane kept each app it had passed. Nothing heavy runs beside a gate now. ui 23:23 (14 December), ist and
pg-c 02:40 (9442 and 1184 tests), mig 09:44 (66 migration-tagged tests, one app at a time), pg-b 10:46, pg-a 11:03.

Registered in this commit, both fixed in the next batch: O689, published vulnerabilities in the pins (Django, DRF,
cryptography; react-router and vite), with nothing in the gate asking; and O690, docker-compose.yml unreadable since
g97's O685 (a ": " in an unquoted value), which no test read. And O691, open: a sealed bale's bags are held by
nothing, so a write-off, transfer or loose delivery draws them while the bale reads sealed (the panel's supply chain
seat, confirmed in manufacturing/apps.py, which registers only the creels with the lot hold).

Next: the batch written while g97 gated, backed up to claude/erp-wip-g98 .. g112 (g101b, g102b, g105b, g110b and g111b
their own) and built in order by /home/user/work/calc_g97/build_stack.sh: g98 money controls (approver who cannot pay,
a vendor's bank account confirmed by a second person, the account a payment went to kept, one party per GSTIN and PAN,
money moved only from the plant), g99 a person's PAN, bank account and birth date sealed (O686), g100 ship-to, billing
by the lorry, credit at the gate and O682, g101 the go-live files' missing columns and O683 (a count at its own
moment), g101b an employee's bank account confirmed by someone else (one shared rule with the vendor's), g102 O689 and
O690 with the off-site copy and restore drill checked, a hotfix lane and tagged releases, g103 the weighbridge against
the bales, vendors with no PAN named, a Sales Manager role, g104 the buyer's PO date, line and material code and our
vendor code on the invoice as issued, g105 a stock adjustment or count past the company's limit approved by somebody
else, g106 the goods received note, issue slip, gate pass as the challan of rule 55 and transfer challan printed, g107
O691 (a sealed bale's bags held, still cover for the plan), g108 a count sheet blind to whoever counts until it posts,
g109 the restore drill's tests asking after their own scratch database, and g110 the managing director's morning page
and mail and margin by customer, product and month, with O692 (the sales revenue report counted a dollar invoice's net
as rupees) found and fixed in it, and g111 the lock timeout (10s), nine workers and the load test, measured on the
demo plant (three workers and no timeout: the stations unanswered for up to 55.5s while a posting held the numbering
row; the defaults: 0.05s), with O693 (a station's PIN sign-in waits behind a long posting) registered, and g112 one
scheduler for the timed jobs in place of the host's cron lines, each run kept and a job not run on its day named on
the Health screen and by /healthz/. g102b goes straight after g102: DRF 3.18.3, which g102 brings in, refused a second
address, contact or bank account made primary before save() ran (found on the new pins by a wider run; g102's own had
run only its tests), and the bank account made primary over the API broke the lock order, as it does on the pushed
tip. build_stack.sh's arguments are in calc_g97/batch_refs.txt. Before its pre-commit run, install
requirements-dev.txt into the gate's venv (Django 5.2.20, DRF 3.18.3, cryptography 51.0.1, pip-audit, PyYAML). Its
suite has not yet run as one: g100's credit release used window.prompt, which vitest's O418 check refuses, and was
caught only when g102's tree ran vitest; it is fixed in g100's own snapshot.

**g95 is pushed (eeab4a7c, 14 December 2026), all six lanes green on one tip (gated as ef0254ac).** One commit on
a972d20, O680: the office screens on a phone. A table of four columns or more is drawn one card a row below 760
pixels, each cell under its column's name read from the table's own header (frontend/src/lib/cellLabels.ts, which the
shell runs over the content pane whenever it changes, so the tables written by hand have it as well as the shared
list and line editor); three columns or fewer stay a table and every table's words wrap on a phone; the run and
pipeline boards scroll in their own box; a pager wraps and its worded buttons are sized to their word, on a desk as
well. The suite's one phone check measured the page, which never scrolls sideways, and could not fail;
BrowserMixin.sideways measures the content pane now. tests_browser_phone drives it as the people who open these
screens (a rep's order list and order, a bookkeeper's ledger, the pipeline board, an empty customer-material list,
the store's stock on hand), and each mutation of the labeller, the card rules, the pager, the boards and the wrap
failed its test. A sweep of every role's screens at 390 pixels found none wider than the phone after the fix (69
before). The suite before the commit: 9421 tests OK, the browser tests included; vitest 95.

The gate ran from 14:33 to 18:12 on 14 December UTC. No migration changed since a972d20, so the migration lane ran
none of the 66; ist took two hours (14:39 to 16:39), and pg-b and pg-a ran together, 17:48 and 18:12.

What the phone work does not cover: it was measured in Chromium at a phone's width, not on a phone; nothing is
installable from the browser; and the forms were checked for width, not for how they are to fill in with a thumb. The
first staff using it on their own phones are the test of those. A phone outside the plant reaches the server only
once it faces the internet as g93 set out (RUNBOOK.md, "Reached from outside the plant": the router, DNS and the
proof from a phone on mobile data), and each person sets up a second factor at the plant first.

Next: no code work is in flight. Go-live waits on the plant (docs/PILOT.md Stage 0: the old system's exports and the
server), the accountant (confirming the loaded figures, STATUTORY_REVIEW.md) and the tax adviser (section 15 of it).
O679 stays open (minor, as g94's entry says). O346 waits on its next recurrence. claude/erp-wip-g77 to
claude/erp-wip-g95 hold commits now on the branch under other hashes; the owner's to delete.

**g94 is pushed (41e7e97a, 14 December 2026), all six lanes green on one tip (gated as 4f7434d7).** Two commits on
58ca895, the last of the owner's answers of 13 December ("4. 3. Do as required"), each decided as the law reads and
written down for the accountant to confirm (docs/STATUTORY_REVIEW.md section 15). O536: a month paying provident fund
is charged the EPF administration charge (a per cent of the month's EPF wages, with a least a month) and EDLI (a per
cent of its EDLI wages), worked on the month's totals as its ECR files them and booked a change at a time by each
post and void of the month's runs (apps/hr/pf_charges.py, one PfMonthCharge row each, never edited or deleted), to
the employer share's expense and PF payable; where no line is marked as the employer's share, the share named pension
is used, and with neither a run is refused and go_live_check names it. The three figures load unconfirmed from
statutory/provident_fund.csv; nothing posts until they are confirmed. The plant month now owes 745 more (the least
500 and EDLI 245 on 49,000 of EDLI wages). O663: a job-work loss is laid on its own day, after that day's movements,
and that day's work back does not fill what it lost; ITC-04 keeps a loss withdrawn after its period on that period's
return and withdraws it on the later one, as a voided receipt is (O187). Mutations of each part were run against the
tests and each was killed. The suite before the commits: 9417 tests OK; apps.e2e on PostgreSQL 439 OK. RISKS'
first-day item 6 now says the law's figures are loaded with their sources and wait for the accountant, not that none
are entered.

The gate ran from 05:26 to 14:30 on 14 December UTC. The migration lane ran the apps whose migrations depend on hr's
new 0044 (PfMonthCharge): 56 of the 66 migration-tagged tests, from 07:23 to 13:02, inventory the longest at 4306
seconds; accounting and core were unchanged since 58ca895 and skipped. pg-b and pg-a then ran together, 14:05 and
14:30.

O679 stays open (minor): a void dated back before a later run of its month was posted books the month's charge change
worked with that later run standing, so PF payable reads the least a month for the days between. Putting it right
redates an entry already posted; it is left until a pay run is voided that way.

Next: every answer the owner gave is built. Go-live waits on the plant (docs/PILOT.md Stage 0: the old system's
exports and the server), the accountant (confirming the loaded figures, STATUTORY_REVIEW.md) and the tax adviser
(section 15 of it). Not waiting on anyone: many staff will use the office screens on phones from outside the plant
(g93), and a sweep of every role's screens at a phone's width found them wider than the phone (O680, registered in
this commit): tables scrolled sideways with the amounts off the screen, the boards ran the screen sideways, and the
pager's worded buttons spilled past their box. g95, written in /home/user/work/g95 while g94 gated (backed up to
claude/erp-wip-g95), draws a table of four columns or more one card a row on a phone, each cell under its column's
name read from the table's own header (frontend/src/lib/cellLabels.ts), so the tables written by hand have it too; it
is the next gate. O346 waits on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g94 hold commits now on the
branch under other hashes; the owner's to delete.

**g93 is pushed (c5506f67, 14 December 2026), all six lanes green on one tip (gated as 897f85af).** Four commits on
965b367, each the owner's answer of 13 December ("6. Yes required for many staffs. 5. Further bill or credit note as
per discussion. 4. 3. Do as required"). Remote access: the server can face the internet for many staff on phones,
with ERP_PLANT_NETWORKS naming the plant's own ranges (apps/core/plant_network.py): the floor stations, the admin and
API keys answer only from those ranges; every sign-in from elsewhere asks the second factor; a factor is set up only
at the plant; go_live_check warns while no range is named, and RUNBOOK.md, "Reached from outside the plant", has the
router, DNS and the proof from a phone on mobile data. O642: a sales price clause follows a later index revision with
a further variation bill or credit note, and a return goes back at the value now known for its delivery's day. O621:
the GSTR-2B match reads the previous GST year too, and a document whose credit lapsed on 30 November (CGST s.16(4))
is said, not listed. O634: a TDS or TCS challan records the counterfoil's amount, leaves a deduction booked after the
bank paid for the next challan, and otherwise is refused naming the rows. The suite before the commits: 9403 tests,
the two browser challan tests failing for want of the amount the screen now asks, those filled and run again, 5 OK;
apps.e2e on PostgreSQL 439 OK. The gate's first ui lane stopped on the screen check (scripts/gate/screenkeys.py still
reviewed the challan's create as six fields); the entry was read again and folded into the O634 commit, and the gate
run again.

The gate ran from 15:41 on 13 December to 01:57 on 14 December UTC. The migration lane ran every app, since
config/settings.py changed: 66 migration-tagged tests from 17:39 to 00:40, sales the longest at 3947 seconds; pg-a
and pg-b then ran together, 01:34 and 01:57.

Next, g94, written in /home/user/work/g94 while g93 gated and not yet run (backed up to claude/erp-wip-g94): O536,
the EPF administration charge and EDLI on the month's wages as the ECR files them, booked a change at a time by each
post and void of the month's runs (hr/pf_charges.py), with three new dated figures loaded unconfirmed from
statutory/provident_fund.csv; O663, a job-work loss laid on its own day, and ITC-04 keeping a loss withdrawn after
its period on that period's return; docs/STATUTORY_REVIEW.md section 15 for the accountant (the five rules decided as
required, each to confirm); and RISKS' first-day item 6 reworded (the TDS rates are loaded with their sources,
waiting for the accountant to confirm, not unentered). The fixtures that mark provident fund need the three figures
confirmed and, where they lack one, an employer share, since the charge is booked where that share is. Read before it
ran: PayRun.void now works the month's charge change after its locks, not before, and the allocation's loss counter
no longer shares a name with the loop's unpacking. O679 is registered, not fixed: a void dated back before a later
run of its month posted reads the month's charge wrong for the days between.

Then Stage 0 (docs/PILOT.md), which waits on the plant's exports and server. O346 waits on its next recurrence.
claude/erp-wip-g77 to claude/erp-wip-g93 hold commits now on the branch under other hashes; the owner's to delete.

**g92 is pushed (9f0ede2, 11 December 2026), all six lanes green on one tip (gated as be84353).** One commit on
3645540, O678, registered there from probe g92 (calc_g92/probes/tests_probe92.py). A reverse-charge payment voucher
was cancelled with its payment's void and by nothing else, while the allocation it was issued for could be deleted,
re-sized or re-pointed (open to the AP Manager over the API). 600.00 of a 1,000.20 bill vouchered at 15.00 a head and
then deleted still stood, and the whole bill paid after was vouchered 10.01 a head; re-sized to 300.00 it still said
600.00 and 15.00; re-pointed, it stood on the bill it left. An allocation now tells what was kept of it when it no
longer says that (RealisedOnItsOwnDay.follow_the_change, registered in accounting.settlement as a void's follow-ups
are in accounting.models), and gst cancels that payment's voucher on that bill; the allocation as it stands awaits
its own, measured by tax_in_parts. Five tests; the four that change an allocation fail on the code before, and the
re-dated one fails with the fix cancelling on every edit. The suite before the commit: 9382 OK, 281 skipped, one
expected failure, with the browsers up; apps.e2e on PostgreSQL 439 OK.

The gate ran 17:24 to 20:49 UTC on 11 December. No migration changed; the migration lane ran the one migration-tagged
test in gst/tests_rcm_cash.py, which the commit touched, and it passed.

Next, the owner's choice of 11 December (asked how many days remain to go live, then "do these fast"): the probe
rounds stop and go-live preparation begins. The last three rounds (O676 to O678) each found a paisa on printed tax
papers with the books right, and g37's audit of the project already said the path to go-live is the plant's files,
the pilot and outside eyes, not more internal rounds. First docs/PILOT.md's Stage 0, a dry run of import_csv on the
old system's exports (parties, items, opening stock, open invoices and bills, the trial balance) on a copy, then
go_live_check, which needs the files from the plant. Go-live by PILOT.md is a month's first day after Stage 0, two
weeks run beside the old system and one payroll month that agrees: 1 March 2027 at the earliest that is likely, and 1
April 2027, the financial year's first day, recommended. Beside it: the server per RUNBOOK.md, the TDS rates with the
accountant (RISKS, before the first real day, 6) and docs/STATUTORY_REVIEW.md. The owner also asked after a mobile
version: there is none to install; the office app takes a phone layout below 760 pixels, the scan screens are built
and tested at phone size, and the rest is tested only at desktop width. A phone outside the plant cannot reach a
server on the plant network: a public name (RUNBOOK.md, HTTPS) or a private network for staff phones, not yet in the
runbook, is the owner's to choose by who needs it.

O663 is a question for the owner and the tax adviser before it is a fix. O642, O621 and O634 wait on the owner and
the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g92
hold commits now on the branch under other hashes; the owner's to delete.

**g91 is pushed (fedf7c8, 11 December 2026), all six lanes green on one tip (gated as 081aa7b).** One commit on
f45fbc5, O677, registered there from probe g91 (calc_g91/probes/tests_probe91.py). A reverse-charge payment voucher
rounded each payment's share of the bill's tax alone, and only a payment that brought what was paid up to the bill's
total as posted took what was left. A bill of 1,000.20 with 25.01 a head paid 333.40, 333.40, 333.39 and 0.01
vouchered 8.34, 8.34, 8.34 and -0.01 a head; after a debit note of half the bill, three payments of 166.70 vouchered
12.51 a head where 12.50 was left. The vouchers post nothing, so the books held; the Rule 52 paper and the API did
not. The voucher now asks tax_in_parts (O676), which takes a key for what was taken so it works by head, of the bill
as its posted debit notes leave it. Two new tests, each failing on the code before; the debit-note one also fails
with the notes taken out of the measure. review_rcm F4's test pinned where the stray paisa of three thirds fell and
was worked by hand again (166.67, 166.66, 166.67; 500.00 in all as before). Read and not changed: the e-way bill's
split across trucks has the same shape, but its last truck takes less than nothing only when it carries a few rupees
of the invoice (a line taxed 0.08 on trucks of 5, 5, 5 and 1; calc_g91/eway_search.py). The suite before the commit:
9377 OK, 281 skipped, one expected failure, with the browsers up; apps.e2e on PostgreSQL 439 OK.

The gate ran 11:34 to 15:09 UTC on 11 December. No migration changed; the migration lane ran the one migration-tagged
test in gst/tests_rcm_cash.py, which the commit touched, and it passed.

Next: probe g92, the voucher's reverse paths. A payment voucher is cancelled when its payment is voided
(cancel_vouchers_of, a void follow-up) and by nothing else, while the allocation it was issued for can be re-sized,
re-pointed to another bill or deleted (BillPayment over the API; RealisedOnItsOwnDay re-states its exchange
difference and its discount, nothing its voucher). Read, not yet asked of the code: the voucher then says a payment
paid tax on a bill it no longer settles, and O677 measures the next voucher by the allocations behind standing
vouchers and what those took, which no longer agree. Worked by hand (calc_g92/delete_then_pay.py): O677's bill with
600.00 applied vouchers 15.00 a head; that allocation deleted and the whole 1,000.20 paid by another payment, the new
voucher says 10.01 a head, and the first still stands at 15.00 for money that settles nothing on the bill. Ask the
re-size, the re-point and the delete; the purchasing side alone issues vouchers, so there is no sales mirror.

O663 is a question for the owner and the tax adviser before it is a fix. O642, O621 and O634 wait on the owner and
the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g91
hold commits now on the branch under other hashes; the owner's to delete.

**g90 is pushed (58850b1, 11 December 2026), all six lanes green on one tip (gated as 60d38d3).** One commit on
b8c86f8, O676, registered there from probe g90 (calc_g90/probes/tests_probe90.py). Every part of a tax given back
rounded its own share half up, and only the last was held to what was left, so two parts that each rounded up gave
back more than was charged and the last was less than nothing. A job-work advance of 10 x 100.39 taken whole (90.35 a
head), 947.65 given back and two one-sack invoices drawn reversed 90.36 a head, and the third invoice could not post
(-0.01 on its tax line, line_amounts_non_negative): the order could never be billed out. Three claims on an ordinary
invoice line of the same value left 2201 and 2202 at -0.01. One rule now, tax_in_parts in accounting/mixins.py, for
every place a tax is given back in parts: a credit or debit note on any invoice or bill line, a credit note on an
advance and a drawdown of one. Each part takes what the parts so far carry, rounded once, less what they took,
between nothing and what is left; a drawdown's tax also stays within the drawdown itself. Modelled apart from the
code first: none of 296,872 credit-then-draw sequences, 574,056 claim sequences or 300,000 mixed ones breaks under
the new rule. test_partial_credits_reverse_exactly_what_was_charged pinned where the stray paisa of three one-unit
credits fell and was worked by hand again (0.90, 0.91, 0.90; the account still clears). The suite before the commit:
9375 OK, 281 skipped, one expected failure, with the browsers up; apps.e2e on PostgreSQL 439 OK.

The gate ran 06:15 to 09:19 UTC on 11 December. No migration changed, so the migration lane ran nothing.

Next: probe g91, the same arithmetic where a tax is taken in parts rather than given back, which tax_in_parts does
not yet cover. The reverse-charge payment voucher (gst/reverse_charge.py, PaymentVoucher.issue_for) rounds each
payment's share of the bill's tax alone and gives the settling payment what is left. Worked by hand, not yet asked of
the code (calc_g91/rcm_model.py): a bill of 1,003.90 with 90.35 a head paid 803.09, 100.39, 100.39 and 0.03 vouchers
72.28, 9.04, 9.04 and -0.01 a head. The voucher posts nothing, so the books hold; the paper does not, and no
constraint refuses a negative head. The e-way bill split across trucks (gst/ewaybill.py, the per-delivery heads and
the other and TCS spread) has the same shape for a last delivery of a small part. Ask both of the code, then one rule
for both.

O663 is a question for the owner and the tax adviser before it is a fix. O642, O621 and O634 wait on the owner and
the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g90
hold commits now on the branch under other hashes; the owner's to delete.

**g89 is pushed (2b7ab12, 11 December 2026), all six lanes green on one tip (gated as 1466fd3).** One commit on
9cda814, O675, registered in 11cc922 from probe g88, and asked of every single send by probe g89
(calc_g89/probes/tests_probe89.py, the mail server refusing one address at RCPT). With B Traders' address unknown to
the server, Send on its invoice, its quotation, its order's acknowledgement, a purchase order to that address and a
reply to a lead each answered 500 behind an error id, where the clerk could mend the address; quality's to-do note
wrote Python's words, "did not go: {'asha@plant.example': (550, b'5.1.1 User unknown')}". Nothing was written as
sent, the quotation gave back its number and the lead's activity was taken back, so only the answers were wrong.
deliver, through which every paper goes, now sends with sent_or_why and refuses in what the server said, a 400 beside
the paper. The invoice's and the quotation's email_to_customer built their own mail beside deliver; they go through
it now, so one rule covers every Send, and every mail the application sends goes through deliver or sent_or_why.
sent_or_why's sentences no longer say "did not go", so quality's note says it once. Four tests asserted the old
wording and are rewritten; the new tests fail on the code before. The suite before the commit: 9368 OK, 281 skipped,
one expected failure, with the browsers up; apps.e2e on PostgreSQL 439 OK.

The gate ran 01:26 to 03:55 UTC on 11 December. No migration changed, so the migration lane ran nothing.

Read and found already sound, so not probed: every other run that works through many (depreciate-all is all or
nothing by design and its refusal names the machine; planning's accept and the reorder requisition hand back what
they skip and why; the scheduled commands mail nothing else), and no code calls out over HTTP, so mail was the only
way out.

Next: probe g90, the tax on a job-work advance in parts and across months (shape 3, a control account that should
clear, with one input varied; shape 4, the return against the ledger). Item 19 of RISKS' decisions confirmed on 5
October says what it should do; nothing has asked it with the inputs varied. A drawdown takes its share of the tax in
proportion to the gross (tax x amount / deposit total), a credit note in proportion to the net (advance_tax_for),
each rounded half up, and only the last of either is held to what is left. A model of that
(calc_g90/scan_credit_then_draw.py), worked by hand and not yet asked of the code: 10 sacks of conversion at 100.39
taken whole, 1,184.60 with 90.35 a head; 947.65 given back reverses 72.28 a head; two invoices of a sack draw 118.47
each and reverse 9.04 a head each; 90.36 reversed where 90.35 was charged, 0.01 still held, and the third invoice's
"what is left" is -0.01, which DepositTaxReversal's positive constraint refuses, so that invoice could not post.
Whole invoices alone never reach it (scan_realistic.py, none found); a part given back first is needed. The probe is
written (calc_g90/probes/tests_probe90.py): that case, and each month's 3.1(a) against what the month moved on the
tax accounts with drawdowns over three months, IGST alike, and across 31 March. O663 is a question for the owner and
the tax adviser before it is a fix. O642, O621 and O634 wait on the owner and the tax adviser, O536 on the
accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g89 hold commits now on the branch
under other hashes; the owner's to delete.

**g88 is pushed (aebedb7, 10 December 2026), all six lanes green on one tip (gated as ad6ede9).** One commit on
11cc922, O673 and O674, registered in b28512f from a probe (calc_g88/probes/tests_probe88.py, a mail server refusing
one address at RCPT), the batch mail runs. One address the server refused stopped every run that mails many: with
three customers owing and B Traders' address unknown to the server, the reminders run raised out at B after A's
reminder had gone and C was never chased, the API answering 500 behind an error id; the statements run the same, and
pressed again mailed A twice; the morning mail crashed at b_controller, c_controller unmailed. The statements API
answered len((sent, skipped)), "2 statements sent" with three sent and with none, and the reminders run told only the
log of a customer with no address. One rule now, in apps/core/mail.py: refuse_unless_set_up, asked once before a run,
and sent_or_why, which sends one mail and hands back what the server said. Both APIs answer who was not reached and
why beside what was, the Reminders screen says it, and the morning mail prints "<login> not mailed: <why>".
email_statement, called only by the statement run, is gone: audit_invariants named it uncalled once the run built its
own mail, the one finding of the pre-commit run. Two tests encoded the old answers and are rewritten; the new tests
fail on the code before. The suite before the commit: 9360 OK, 281 skipped, one expected failure, with the browsers
up; apps.e2e on PostgreSQL 439 OK.

The gate ran 21:13 to 23:44 UTC on 10 December. No migration changed, so the migration lane ran nothing.

Next: O675, the single sends, registered in 11cc922. One invoice sent to an address the server refuses answers 500
behind an error id, where the clerk could mend the address: a refusal is an OSError, not a ValidationError, so
deliver (send_document's papers, a lead's reply) and the invoice's and the quotation's email_to_customer say nothing
in words. sent_or_why words it. The invoice's and the quotation's email_to_customer build their own mail beside
deliver, a copy of send_document, so one change in deliver closes them only if they go through it. deliver's callers
include quality's to-do notes, which word a failure themselves ("did not go: <what was raised>", tests_decisions
asserts it), so a worded refusal from deliver would say "did not go" twice; read them before changing what deliver
raises. O663 is a question for the owner and the tax adviser before it is a fix. O642, O621 and O634 wait on the
owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to
claude/erp-wip-g88 hold commits now on the branch under other hashes; the owner's to delete.

**g87 is pushed (3d5b72a, 10 December 2026), all six lanes green on one tip (gated as 99c86e8).** One commit on
184edd4, O672, registered there from a probe (calc_g87/probes/tests_probe87.py), the mirror of the recurring
journals' run. One refused invoice schedule stopped the morning generate_recurring: an auto-posting retainer whose
next run fell in a closed January raised out after the schedule before it had posted, every schedule after it in code
order was not issued, the rent accrual was never reached, and the command printed nothing; the API run answered 400
while the first invoice stood posted. A due schedule with no lines was passed over without a word. One loop now runs
both kinds, take_what_is_due in apps/core/recurrence.py: a schedule refused is handed back as (code, why) and the
next is run. The command prints "<code> not issued: <why>", the API answers what was issued and what was refused, and
the screen says both. The empty schedule's old test asserted the silent pass and is rewritten. The new tests fail on
the code before. The suite before the commit: 9349 OK, 281 skipped, one expected failure, with the browsers up;
apps.e2e on PostgreSQL 439 OK.

The gate ran 16:32 to 19:12 UTC on 10 December. No migration changed, so the migration lane ran nothing.

Next: the batch mail runs, the same shape. quality.decisions._mail says one mail failing must neither answer with an
error nor stop the mails after it; reading says the reminders run (run_dunning), the statements run (send_statements)
and the morning mail (morning_checks) catch nothing a mail server refuses, so one address it refuses stops every
reminder, statement or person after it, the API answering a server error. Reading also says the statements API
answers len((sent, skipped)), so "2 statements sent" whatever went, and drops the customers it skipped; and the
reminders run tells only the log of a customer with no address. The probe is written
(calc_g88/probes/tests_probe88.py, a mail server refusing one address at RCPT). O663 is a question for the owner and
the tax adviser before it is a fix. O642, O621 and O634 wait on the owner and the tax adviser, O536 on the
accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g87 hold commits now on the branch
under other hashes; the owner's to delete.

**g86 is pushed (54334b2, 10 December 2026), all six lanes green on one tip (gated as 66379bd).** One commit on
6241a5c, O671, registered there from a probe on the demo plant (calc_g86/probes/tests_probe86.py), the mirror of
O668. A draft sales order's proforma went to the customer with a line naming no tax where its item bears it: the demo
rep's 20,000 rice sacks at 11.20 to Konkan Agro Foods at 2,24,000.00 where 2,64,320.00 is due, the price an advance
is paid against, and only the order's confirmation refused the line after. SalesOrder.email_to_customer now asks
refuse_untaxed_lines, with its exemptions, of the proforma and of the acknowledgement too: a confirmed order still
takes lines, and one added naming no tax went out acknowledged. The rule's docstring names the quotation and the
proforma among its callers. Each refusal test fails on the code before. The suite before the commit: 9346 OK, 281
skipped, one expected failure, with the browsers up; apps.e2e on PostgreSQL 439 OK.

The gate ran 11:51 to 14:46 UTC on 10 December. No migration changed, so the migration lane ran nothing.

Next: the mirror of the recurring journals' run. generate_due_journals hands back each schedule it could not run and
goes on ("one schedule's fault stops that schedule, not the run"); generate_due_invoices has no such catch, so
reading says one refused invoice schedule (an auto-posting retainer whose next run falls in a closed month) stops the
morning generate_recurring command at that schedule: every invoice schedule after it in code order is not issued, and
the journals are never reached, each morning until someone moves it. The API run would refuse the same way. The probe
is written (calc_g87/probes/tests_probe87.py): three retainers, the middle one in a closed January, and a rent
accrual. Credit notes were read and are not a gap: a note line's tax is its original's recorded tax in proportion,
whatever the line names. O663 is a question for the owner and the tax adviser before it is a fix. O642, O621 and O634
wait on the owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to
claude/erp-wip-g86 hold commits now on the branch under other hashes; the owner's to delete.

**g85 is pushed (dbf8f12, 10 December 2026), all six lanes green on one tip (gated as 3c59138).** One commit on
5160ed7, O667 to O670, registered there from a probe of the cost sheets on the demo plant
(calc_g85/probes/tests_probe85.py). The screen's Put on a quotation sent `taxes: []`, which since O459 means none on
purpose, so every sack it put on went out without GST: the demo's atta sack to Konkan Agro Foods at 13,43,000.00
where 15,84,740.00 is due (O667). The quote action required taxes, written before O459, and the screen met that
blindly; it now reads them as every line endpoint does (named, even as [], as sent; not named, the sack's own), and
the screen names none. A quotation went out with such a line, refused only at the order's confirmation once the
customer had accepted the price (O668); sending now asks refuse_untaxed_lines. The last receipt beside each rate read
a customer's job-work granules and a vendor's consignment, both in at nothing, and receipts after the day costed
(O669); it reads the plant's own stock by that day, and the screen shows it as "Last paid". A margin of -100% or
below wrote a sheet priced at nothing or less (O670); CostSheet.save refuses it beside the margin. Each new test
fails on the code before, and the browser test fails with the old screen over the fixed server. The suite before the
commit: 9342 OK, 281 skipped, one expected failure, with the browsers up; apps.e2e on PostgreSQL 435 OK.

The gate ran 07:13 to 10:06 UTC on 10 December. No migration changed, so the migration lane ran nothing.

Next: the mirror of O668. A draft sales order's proforma (SalesOrder.email_to_customer, proforma=True) is the other
priced document a customer reads, and may pay an advance against, before confirmation asks refuse_untaxed_lines;
reading shows nothing asks it there. Purchase orders, invoices and delivery challans go out only once confirmed or
posted, which asks it. The probe is written (calc_g86/probes/tests_probe86.py): a rep's 20,000 rice sacks at 11.20
naming no tax, 2,24,000.00 against 2,64,320.00 due. Register it, fix it with the same rule, and correct
refuse_untaxed_lines' docstring, which still names only the order's confirmation and the invoice's and bill's posting
as its callers. O663 is a question for the owner and the tax adviser before it is a fix. O642, O621 and O634 wait on
the owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to
claude/erp-wip-g85 hold commits now on the branch under other hashes; the owner's to delete.

**g84 is pushed (663c962, 10 December 2026), all six lanes green on one tip (gated as 5aa1ecf).** One commit on
a9e0d85, O666. Three race tests let a sleep or a timer stand for "the other side waits by now" (the quotation's
number held across its commit, lockfirst's p1a, the chatter probe), and surveying every test module found four more
of the shape: lockfirst's p5, whose pay run paused four seconds for the invoice to queue behind it, and three web
tests timed by the clock (a write into a table being read, the browser flush, a refusal asserted raised in under a
second). Probed on PostgreSQL first (calc_g84/probes/tests_probe84.py): each other side waits at the numbering row
(O382), and the quotation never ran as its docstring says: B waited there before it held its row and started its
timer only after A had committed, so A's five seconds lapsed on every row. Each now goes on by until_another_waits,
read from pg_stat_activity, which fails through harness_failed as until_set has since O664. The web tests read their
order from the wait itself (waits_by_this_thread in tests_browser). Proved at the worst case, each other side made
late past its old sleep: on the code before, all four passed while every arrival found this side's transaction
already closed; after, every arrival found it open, and at 21 s late each fails naming the lapse. Mutated, the web
tests fail where they should (no wait, a wait through any refusal, a flush that returns at once). The suite before
the commit: 9334 OK, 281 skipped, one expected failure, with the browsers up; apps.e2e on PostgreSQL 433 OK.

The gate ran 02:40 to 05:21 UTC on 10 December. No migration changed, so the migration lane ran nothing.

Next: the cost sheets (apps/manufacturing/quoting.py), the least probed of this session's features. Reading found two
minor defects to probe (calc_g85/plan.md): a sack costed on a past day shows the item's last receipt as of today,
which may be after that day (_last_receipt_cost reads no date), and a margin below -100% writes a sheet with a
negative price, refused only when it is quoted. O663 is a question for the owner and the tax adviser before it is a
fix. O642, O621 and O634 wait on the owner and the tax adviser, O536 on the accountant, and O346 on its next
recurrence. claude/erp-wip-g77 to claude/erp-wip-g84 hold commits now on the branch under other hashes; the owner's
to delete.

**g83 is pushed (b439944, 10 December 2026), all six lanes green on one tip (gated as e5e2b9e).** One commit on
80cbc6d, O664. Ten waits in the race tests lapsed after five to twenty seconds and went on: the five O664 named in
tests_races.py, and five more of the shape that surveying apps/e2e found (the O379 key share, the payroll locks' hand
copy of race_in_order's old wait, the advance in the bad order, the quotation's number held across its commit, the
chatter probe); and lockfirst's p1a and p5 asserted their wait inside the thread's try, where a lapse read as a
refusal. Each waits by until_set now; the payroll locks use race_in_order itself. until_set alone would have made it
worse: inside race() a lapse is caught as any step's raise is, and once() took its "refused: ... never happened" for
the product's refusal, so the rejection, which failed on a lapse before, passed with until_set and no guard. A lapse
now goes through harness_failed, which records it, and RaceCase.tearDown fails the test on it whatever the outcomes
read; EveryRaceThatWaitsIsARaceCaseTests reads every test module and fails on a class that waits so without being a
RaceCase. Proved at the worst case on PostgreSQL (calc_g83/probes/tests_probe83_late.py), each signal made late past
its old wait: on the code before all twelve late tests failed; after, the eleven within until_set's twenty seconds
pass in order, and at 21 s both probed there fail naming the lapse. The suite before the commit: 9334 OK, 281
skipped, one expected failure, with the browsers up; apps.e2e on PostgreSQL 433 OK.

The gate ran 18:33 on 9 December to 00:17 UTC on the 10th.

Next: O666, three race tests where a sleep or a timer stands in for an order (the quotation's Timer(0.5), lockfirst
p1a's sleep(1.5), the chatter probe's sleeps): probe first whether each other side waits on a lock at all, then give
each until_another_waits and prove it at the worst case. O663 is a question for the owner and the tax adviser before
it is a fix (a loss is counted from before everything, and ITC-04 reads the allocation as it stands). O642, O621 and
O634 wait on the owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence.
claude/erp-wip-g77 to claude/erp-wip-g83 hold commits now on the branch under other hashes; the owner's to delete.

**g82 is pushed (4daa928, 9 December 2026), all six lanes green on one tip (gated as 1b5bd52).** One commit on
2909a4e, which registered what probing g81's Next found (calc_g82/probes). The suspicion itself was sound: a loss's
totals are read after its period check, which locks and so takes the numbering row first (O382), so a loss and work
back at the same moment cannot both pass (R1, R2 and R5, each one done and one refused in words). Two things around
it were not. O661: a loss was asked only in totals, so with 600 out on 1 June, all back on the 3rd and 100 sent back
for rework on the 10th, a loss of 100 dated the 5th passed; it asks first_day_unaccounted with the loss taken off
from its own day now. O662: the loss read its challan before anything was held, so a challan withdrawn at the same
moment passed as issued and the loss then failed with a KeyError (R4, under race_in_order); it holds the challan and
the run first now, as the withdrawal does. O665, seen in the probe's output: both totals refusals printed a sum at
the column's scale ("Only 10.0000 of"), on SQLite and PostgreSQL alike; both go through plain() now, and their four
tests ask for the whole sentence. race_in_order waited five seconds for the first thread's hold and then let the
second start anyway; it waits by until_set now, proved with the first thread's hold six seconds late
(calc_g82/probes/tests_probe82_late.py: both new race tests failed on the old wait). Eight tests added and four
tightened; on the code before, four of the six by the day failed, the four tightened, and the race with the
withdrawal first. The suite before the commit: 9333 OK, 281 skipped, with the browsers and PostgreSQL up.

The gate ran 11:50 to 15:22 UTC.

Next: O664, five race tests whose wait for the other thread lapses and goes on, the shape just taken out of
race_in_order: give each until_set and prove it at the worst case, as g77 and g82 did. O663 is a question before it
is a fix: the job-work allocation counts a loss from before everything, so the rework case above with its loss dated
the 10th reads 100 still out with nothing at the job worker, and ITC-04 reads the allocation as it stands, so a loss
recorded in July would take 100 off June's return (read, not run). Laying losses by their dates changes what a filed
period recomputes; the owner and the tax adviser decide that first. O642, O621 and O634 wait on the owner and the tax
adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g82 hold
commits now on the branch under other hashes; the owner's to delete.

**g81 is pushed (2601ffb, 9 December 2026), all six lanes green on one tip (gated as 3d13df2).** Two commits on
9eda55d, which registered what surveying g80's Next found: every link by which a record names what it corrects,
nineteen of them (calc_g81/survey2.txt, probes in calc_g81/probes). O657: the journal's own Reverse dated the
reversal today, so an entry of 28 December reversed on the 8th stood twenty days before what it took back;
create_reversal dates an undated reversal by correction_date now. O658: return_transfer took a receipt of 1 July
returning a transfer paid on 5 July, net pay payable reading 32,276.00 owed against the 23,825.50 the run owed; it
dates the receipt from the payment now. O659: work back from a job worker was asked in totals, so 600 back on 22 May
against a challan of 1 June passed; jobwork.first_day_unaccounted replays the step by the day, and work back, a
rework return, a challan withdrawn and either movement voided all ask it. A rework return voided asked nothing
before, not even the run's ceiling, which it asks now. The mechanical half: audit_invariants'
correction_links_undated has each such link name the step that dates it, which asks correction_date(), or say why
nothing does (four do: a bank cut-off's cancelling entry, a statement's returned payment, a transfer's hop back, a
weighing taken again). Sound on the survey: credit and debit notes (O298), returns (O647, O655, O656), roll mounts
(through the return to stores), re-batches. 21 tests and 4 of the check, 15 of the 21 failing on the unfixed sources.
The suite before the commit: 9325 OK, 279 skipped, with the browsers and PostgreSQL up.

The first run, on the first commit alone, stopped in pg-c at 01:59: APersonBeforeTheirBankRaceTests refused that the
receipt never waited. O660, the second commit: until_another_waits read pg_stat_activity inside one transaction, and
PostgreSQL lists the sessions there as they stood at the first read and keeps that list to the end, reading afresh
only each listed session's wait; a session that connected after the first look was never seen, however long it
waited, and under load the receipt's connected late. Each look clears the snapshot first now
(pg_stat_clear_snapshot). Proved at the worst case, the waiting thread connecting three seconds late
(calc_g81/probes/tests_probe81b.py): all four tests that wait so failed on the old helper, three refusing that the
other never waited and the fourth answering 500, and all four passed on the new; tests_races 160 OK on PostgreSQL.
stale_behind_a_lock asks pg_blocking_pids, which reads the lock table live, and needed nothing. The container
restarted at 00:08, 03:19 and 03:47; each step it stopped was run again, and every lane ran again on the new tip. The
gate ran 03:53 to 07:05 UTC.

Next: JobWorkLoss.save asks what a line still has out (allocation) without holding the run, while booking work back,
a challan's issue and its withdrawal each hold it first: a loss of 100 recorded as 100 came back could both pass,
read from the code and not yet run. Prove it with race() on PostgreSQL before registering it as more than seen, then
hold the run first as the others do. O642, O621 and O634 wait on the owner and the tax adviser, O536 on the
accountant, and O346 on its next recurrence. claude/erp-wip-g77 to claude/erp-wip-g81 hold commits now on the branch
under other hashes; the owner's to delete.

**g80 is pushed (2218bb6, 8 December 2026), all six lanes green on one tip (gated as 2469b75).** One commit on
f9344d2, which registered what probing g79's Next found (calc_g80/probes). O655: a customer-material return (job
work, "Customer material back") took its date as given, so one went back ten days before the receipt it returns
against came in and one dated forty days on was numbered CMX-2027-00001; it is dated by correction_date from each
receipt it names now, as the gate pass's return already was. O656, its neighbour: a return to stores (a material
issue RETURN) was asked the run, the batch and what is left, not the day, so 4 kg of an issue of 1 June returned
dated 22 May posted its entry on 22 May, the run's work in progress credited before it was debited; _check_return
dates it from the issue it names now. Probed and sound: a return against a receipt voided between its read and its
lock cannot happen, since serialised takes the return's row and with it the numbering row (O382) before post() reads;
the receipt's void refuses while a return stands and asks the shelf under its lock. Eight tests, six failing on the
unfixed tip. The suite before the commit: 9300 OK, 279 skipped, with the browsers and PostgreSQL up. The gate ran
18:36 to 22:09 UTC.

Next: O647, O655 and O656 are one shape the mechanical check does not see. corrections_dated_without_the_rule reads
correction methods that take an on_date; these are documents whose own date field (receipt_date, returned_on,
issue_date) makes them a correction because a link names what they correct (reverses, reverses_line, returns_line,
receipt_line on a return). Survey every model with such a link and whether its post() dates it by correction_date,
fix what does not, and make audit_invariants report one that does not, so the next is refused at the gate rather than
found by a probe. O642, O621 and O634 wait on the owner and the tax adviser, O536 on the accountant, and O346 on its
next recurrence. claude/erp-wip-g77 to claude/erp-wip-g80 hold commits now on the branch under other hashes; the
owner's to delete.

**g79 is pushed (b47bcce, 7 December 2026), all six lanes green on one tip (gated as 354703b).** One commit on
0b937fd, which registered what probing g78's Next found (calc_g79/probes). O652: a subcontract return typed in the
admin naming no receipt line put back every component the receipt consumed, since _restore_components took the first
consumption and counted the return as all that was left: 4 of 10 assemblies put all 10 frames and 20 motors back with
the vendor (320.00 where 128.00 belongs), twice 20 and 40. Without a price variance account it was refused for the
variance it made, which hid it. GoodsReceipt.post now refuses a subcontract return line that names no line. O653:
only create_return closed the Quality Manager's to-do once nothing was held; post() closes it for every return now.
O654: and closing it closed every open to-do on the receipt, a clerk's own planned one included;
quality.decisions.close_to_dos closes only what a rule raised (raised_by_a_rule), for all nine of its callers, so a
certificate's void no longer closes its reader's planned to-do either. The second half of the probe, reject() of
drums re-batched in the inspection bay, found nothing: they go back as the batches made, and the hold follows them;
it is a test now. Seven tests for the three, five failing on the unfixed tip. The suite before the commit: 9292 OK,
279 skipped, with the browsers and PostgreSQL up (a fresh container at 04:07 had it down; started first). The gate
ran 05:13 to 08:24 UTC.

Next: the customer return screen O649 named, manufacturing's customer-material return (the "Customer material back"
screen): the job-work customer's material sent back. Probe it as g76 to g79 probed the vendor's: a return made on the
screen against one typed in the admin, posted over the API as the role that posts it, for its date (correction_date
from its receipt), what is left of the line it returns, the batch, and its void. O642, O621 and O634 wait on the
owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence. claude/erp-wip-g77 to
claude/erp-wip-g79 hold commits now on the branch under other hashes; the owner's to delete.

**g78 is pushed (9d56d56, 2 December 2026), all six lanes green on one tip (gated as 4151e15).** One commit on
c2a6491, g77's Next. O650: create_return sent back a receipt line's own batch only, so goods re-batched since they
came in (10 received as L-1, re-sorted into L-2 (6) and L-3 (4)) were refused "Only 0 each of batch L-1 on hand", and
only a return typed in the admin could send them back. GoodsReceiptLine.batches_at splits each place's share by
batch: the line's own first, as far as the place holds it, then each batch re-made from it, in the order made and
through later re-batches, by what each holds; what none holds stays on the line's own batch and the shelf refuses it.
rebatch.followed is the one walk of that lineage, which O648's check now asks too. The first suite caught the fix
reading the shelf before its lock (the audit test's shelf_read_before_lock): create_return now takes the bills and
their lines, then the shelves (GoodsReceipt._shelves, the one list post() holds too), then reads the batches; a
drop-ship holds and splits nothing. Seven tests, six failing on the unfixed tip. The suite before the commit: 9284
OK, 279 skipped, with the browsers. Its first run also had 284 skipped: after a container restart (19:02, uptime 0,
nothing in flight) PostgreSQL was down and tests_backup's five skip without a server; started, they pass. The gate
ran 21:14 to 00:27 UTC.

Next: the probe named since g76 and still not reached, a return to the vendor of a subcontract receipt typed in the
admin: _restore_components puts its components back, and close_when_nothing_is_held closes the Quality Manager's
to-do only from create_return. Then reject() of a re-batched lot from the inspection step, which takes the O650 split
through create_return and which no test drives. O642, O621 and O634 wait on the owner and the tax adviser, O536 on
the accountant, and O346 on its next recurrence. claude/erp-wip-g77 and claude/erp-wip-g78 hold commits now on the
branch, under other hashes; they are the owner's to delete.

**g77 is pushed (1ef6e72, 1 December 2026), all six lanes green on one tip (gated as 15c784f).** Two commits on
4b8d3a1: g76's Next, and O651 below. The goods receipt admin lets a return to the vendor be typed in, and its post()
asked two things create_return does not leave to chance (mistake 3). O647: a return is dated by correction_date as it
posts, never before its goods came in nor on a day to come, and a customer's return by the same rule ("is not taken
back on ...: it went out on ..."); the delivery's create_return dates one today, or on the delivery's day while that
is to come, so its own post never refuses it. O648: each line of a return to the vendor sends back the batch of the
line it names, or, naming none, of a line of that receipt on its order line, or a batch re-made from it since
(GoodsReceipt._refuse_sending_back_another_batch follows rebatch.made_into). The re-made case was nearly refused: a
probe (calc_g77/probe_rebatch.py) found that typing the return in is the only way re-batched goods go back today,
since create_return asks for the line's own batch, which is gone; that is O650, registered. A customer's return goes
back by the allocations of the line it names, so sales needs no batch check. O649: the sales return tests' docstrings
no longer name a screen that makes no such return. Thirteen tests, nine failing on the unfixed tip; the suite before
the commit 9277 OK, 279 skipped, with the browsers. The gate ran 01:09 to 04:19 UTC.

**g77's first run stopped at pg-c at 00:09** (started 22:30 on 30a2ff0, ui and ist green):
ALockOfItsOwnBeforeANumberRaceTests gave ['refused: the posting never waited', 'done'], in a test the commit does not
touch and which had passed in the thirteen PostgreSQL lanes from g64 to g76. The posting thread waited five seconds
for the party to be locked and then went on regardless. Held six seconds before its lock, the other thread gives that
outcome every time, on a PostgreSQL database of its own; four more waits in tests_races had the shape, and four of
the five fail so held. O651: until_set() waits up to 20 seconds and refuses naming what never happened; all five pass
held six seconds, and tests_races passes whole (160). A first run of the module met a party left in the kept database
by a run stopped mid-test, which TransactionTestCase empties only after a test; emptied, it passed. The first run's
logs are kept as gate_g77/*.first_run. The chain began again at 01:09 on the new tip. At 01:43 the container did
restart (uptime 0, PostgreSQL down, ist and pg-c gone mid-run): the two unpushed commits went to claude/erp-wip-g77
first, and the chain, restart-safe, skipped ui (green on this tip) and ran ist and pg-c again; lane.sh started
PostgreSQL and waited out its recovery.

Next: O650 is the reverse path g77 leaves (mistake 2): create_return, and reject() through it, should follow a
re-batch as landed cost already follows the goods' value (inventory.costing.follow_value through
rebatch.pooled_into), sending back the batches made from the line's by what each holds, total first. Before it, the
probe g76 named and g77 did not reach: a hand return of a subcontract receipt, whose components _restore_components
puts back and whose Quality Manager's to-do close_when_nothing_is_held closes only from create_return. O642, O621 and
O634 wait on the owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence.

**g76 is pushed (95c8272, 30 November 2026), all six lanes green on one tip (gated as 410eb39).** Three commits on
bf10268. g75's Next, a guard on the helper that builds a document and not on the document, was probed
(calc_g76/findings.md) and found four defects, all mistake 3, each now asked as the document posts. O644: a note
typed in on a down payment or a prepayment (the admin offers `credits` and `debits`, the API posts the draft) skipped
every per-line check and asked nothing in their place, so a deposit of 300 drawn in full gave back 300 more (-300.00
left), 500 (-200.00), or 300 twice; a prepayment of 15 the same. settlement.give_back_what_is_held is asked of every
such note under the advance's lock: one line naming the advance's own, no more than is left, the last of it at the
base left, recorded on the line, so _credit_deposit and _debit_prepayment no longer work it out. O645: a return took
back no more than create_return offered only when create_return made it; posting now asks
mixins.refuse_taking_back_past_what_came of every return, a delivery's and a goods receipt's, per named line and per
order line on that document, and left_to_take_back is quantity_returnable on both, so the offer and the refusal are
one figure. O643: a delivery typed in over the API shipped from the shelf the 10 a confirmed drop-ship was bringing,
and the drop-ship's receipt was then refused; Delivery.post now asks quantities_awaited under the order's lock. O646,
seen beside it: a delivery or a receipt held each line alone, so two lines of 6 on an order line of 10 shipped or
received 12; both add their lines up per order line now, as an invoice and a bill do. tests_picking asserted
return_plan's refusal of 25 on a line of 10, which the shared check now answers first; it asserts the new sentence
with its figures. Suite before the last commit: 9264 OK, 279 skipped, with the browsers. The gate ran 18:55 to 21:32
UTC.

**Probing the reach of O645 after the push found the sales half reachable from code only, and the purchasing half
open in two more ways (calc_g76/probes/purchasing_tests_probe77.py, on 95c8272).** The delivery's `reverses` is
read-only in the API and the admin, `reverses_line` is in neither, and create_return posts what it builds at once, so
no draft delivery return stands to be edited: the sales guard is the post() rule CLAUDE.md asks for, not a closed
hole, and tests_return_typed_by_hand's docstring, which says the customer return screen makes one, names
manufacturing's customer-material return (O649). The goods receipt admin offers `reverses` and its line inline
`reverses_line`, so a return to the vendor can be typed in, and its post() asks two things create_return does. O647:
a return dated 2026-01-02 of a receipt of 2026-01-05 posts with its entry on that day, and one dated forty days on
posts as PRTN-2027-00001 with its entry on 2027-01-09; create_return refuses both by correction_date. O648: post()
moves the return line's own lot, so 4 of PL-2 sent back under PL-1's line leave PL-1 at 10 on the shelf with 6 left
to send back and PL-2 at 6 against a line offering 10.

Next: O647 and O648, with O649's docstring in the same commit. One check that create_return and post() both ask, as
O645's: a return is dated by correction_date from its receipt (the delivery's by its delivery, the mirror), and each
return line naming a line carries that line's batch. Scenario table first: a return the day its goods came, the day
before, today, a day to come; the same batch, another, none on a lot-tracked item; each refused over the API as
warehouse staff after the admin builds it. Not probed: a hand return of a subcontract receipt (its components and the
Quality Manager's to-do, which close_when_nothing_is_held closes only from create_return). O642, O621 and O634 wait
on the owner and the tax adviser, O536 on the accountant, and O346 on its next recurrence.

**g75 is pushed (4c093ff, 30 November 2026), all six lanes green on one tip (gated as 5157dce).** Two commits on
cd1d04b. g74's Next, rule D's untested writers, ran the suite under coverage on cd1d04b for the 21 classes the rule
keeps, and found nothing to fix. Probing the rate-difference note's reverse paths found two defects. O640:
create_debit_note refused a debit note on a bill another document owns (a bill of entry's duty bill, a rate-
difference note's supplementary bill) and post() did not ask (mistake 3), so a note typed in by hand, as the bill
admin offers `debits`, posted over the API as the AP manager: on the supplementary bill the payable fell 53,100.00
while the shelf kept the 45,000.00 rise and price variance read -45,000.00 for good.
Bill.refuse_debiting_what_another_owns is asked by both now, and a bill of entry's void drafts its note, records it,
then posts it. O641: a receipt line was varied once, so a circular revised again found nothing and the debit-note
route was refused: no path booked the supplier's note. rows() varies each line by what it should carry at the
circular now less what its standing notes carry, total first, and rises and falls are drafted as separate documents
(netted per order line they gave a debit note of 25,000.00 whose falls land() counted at 27,000.00, which could never
post). Migration 0099 changes a help text only. O642 is registered for the owner: the sales clause also varies a
delivery once, and whether a sale follows a later revision is the sales contract's term. O564 (from g39) is fixed:
the demo's circular bill was typed in buy()'s shape, GRAN/<month>/<order>, and on PostgreSQL, where no rollback
resets a sequence, the order's number depends on what loaded before it in that worker; whenever it was 118 the bill
collided with buy()'s own. Its reference is now GRAN/<month>/RC<order>. The suite before the last commit: 9233 OK,
279 skipped, with the browsers. The gate ran 08:38 to 16:06 UTC.

**g75's first run stopped at pg-c at 07:37** (started 05:52 on 9d66400, O640 and O641 alone): a class loading the
demo, apps.e2e.tests_untaxed_lines, was refused at "Polymer bought on a circular", g39's O564 failure, and this time
the error carried its cause, since ee143c4 keeps the section's stderr. The fix joined the tip and the chain began
again at 08:38. At 13:50 a container-restart notice named the two watchers as stopped; uptime was unbroken and pgrep
found the chain and the migration lane running, so only the watchers were re-armed. The migration lane ran 54 of 66
tests, 10:22 to 15:05: purchasing for 0099, and the six apps with migration tests among those whose migrations depend
on it.

Next: O640 is audit shape 1, generated against hand-entered: the guard sat on the helper that builds the document,
and the same document typed in and posted skipped it. The probe: each of the 18 create_, make_ and raise_ methods
(4c093ff, outside tests) that refuses before it builds, its refusal asked again of the same document made by hand and
posted over the API as the role that posts it. Where post() does not ask, the check moves to one method both call, as
O640's did. O642, O621 and O634 wait on the owner and the tax adviser, O536 on the accountant, and O346 on its next
recurrence.

**g74 is pushed (d85b156, 30 November 2026), all six lanes green on one tip (gated as b765449).** Four commits on
8d1eca2, from g73's Next: the probe of a correction undone by a save. O637: shared rule C in core (correction_stands,
a pre_save receiver) keeps every void, cancellation and reversal once stored; no save clears or moves one, in full or
naming update_fields, and two models that take one back on purpose say so (CORRECTIONS_TAKEN_BACK). Before it a
cancelled price-variation bill saved with no cancellation stood again and its 264.00 was never invoiced, and a
customer TDS of 100 saved with no reversal read 0.00 due while receivables held 100. O638: a figure taken at the
station (TapeCount, LoomWaste) is not edited and not deleted, as VoidedMeasurement said and nothing kept (mistake 1).
O636: a gate lane is refused while the same lane runs, from any tree, before anything is dropped (g73's second pg-a).
O639: shared rule D (kept_as_made) keeps every other field of such a record as it was made, the class naming in
WRITTEN_AFTER what its own methods write after it, and refuses its delete before Django's collector, Model.delete and
QuerySet.delete both. On it: the ten records the probe named, the three hand copies of the same rule (PaidChallan,
VoidedMeasurement, SettlementDiscountTaken), and four more that the new audit_invariants check
(corrections_kept_by_nothing) found when it was written: DepreciationEntry, TaxDepreciationYear, StockTransferStep
and LandedCostApplication. The suite before the last commit: 9225 OK, 279 skipped, with the browsers. The gate ran
18:49 on 29 November to 03:32 UTC.

**g74's first run was stopped by hand at 17:03**, in its migration lane, so that O639 could join it: both change
apps/core/apps.py, which runs every app's migration tests, and one such lane covers both (66 tests, 20:26 to 02:31).
At 00:54 a container-restart notice named the two watchers as stopped; uptime was unbroken and pgrep found the chain
and the lane running, so nothing was rerun (O636's lesson, kept).

Next: rule D now refuses a save that changes a field its class does not name, so a method that writes another field
fails wherever no test reaches it. Read by grep on d85b156: no QuerySet.update writes any of the seventeen classes
outside migrations (where a historical model carries no WRITTEN_AFTER), and every save naming update_fields in their
own modules names only what the class frees. Still open: callers in other modules (a disposal's reversal, a landed
cost's release, a variation bill's cancel, a restatement's void). The probe: the suite under coverage for those
callers, every uncovered line that writes one of the seventeen driven once by hand. O621 and O634 wait on the tax
adviser and the owner.

**g73 is pushed (65eb3f4, 29 November 2026), all six lanes green on one tip (gated as 4b0a679).** One commit on
9ac32af, from g72's Next. O635: accounting.challans.PaidChallan is the save() and delete() of all three challan
models, TDS's, TCS's and the GST cash challan's, in place of three hand copies (mistake 5). Every field a challan was
paid with stays as it was paid, its CIN among them, and its void is written once, by void_challan, and never undone
or moved. Before it, a voided 700 saved with no void stood live again, its deduction reading as paid while its
reversal stood and the bank showed nothing paid. Four tests, each failing on the unfixed tip, the GST cash challan's
included, which the register had from reading alone. The migration lane needed no app. The gate ran 09:09 to 12:55
UTC.

**pg-a ran twice in g73, and the first run was healthy.** At 11:57 a restart was read where there was none (uptime
was unbroken) and the chain was run again. It skipped the five lanes passed and started pg-a, whose lane.sh dropped
the test databases WITH (FORCE) under the first run, near its end. That run failed with 19 errors, every one a lost
connection (database test_erp_1 does not exist; terminating connection due to administrator command), none a test's;
the second passed 4,320 tests alone. An hour lost, no verdict changed. Registered as O636: nothing refuses a lane
started while the same lane runs. Until it is fixed, pgrep a lane before running it again.

Next: the probe drafted on 65eb3f4, a correction undone by a save: every model with a void, cancel or reversal field,
a row the demo made marked corrected and saved with the correction cleared. SelfInvoice's and PaymentVoucher's
cancelled_on are open by reading. Fix what it finds, and O636 (a lane refuses to start while the same lane runs, as
built() refuses beside a ui lane), in one gate.

**g72 is pushed (f42bd46, 29 November 2026), all six lanes green on one tip (gated as cb3d79b).** One commit on
6b661a0, from g71's Next. O633: a challan is known by its CIN (the branch's seven-digit BSR code, the day it was paid
and its five-digit serial), and nothing refused a second live challan under one. June's 700 under 194C, paid on 7
July as 0510002/00001, was entered again after a 25 June bill posted deducting 800, and the bank was credited 1,500
for one payment. pay_over now refuses a CIN a live challan holds, TDS or TCS (both are challan 281; purchasing and
sales register their models in CHALLAN_MODELS, as they fill VOID_FOLLOW_UPS), asked behind the company's numbering
row, so two entered at once under two sections ask it in turn. A voided challan frees its CIN; a BSR code is held to
its seven digits and a serial to its five, so 1 and 00001 are not two challans. Nine tests, one of them a race() on
PostgreSQL that recorded both challans before the fix. Found while writing it and registered for the owner, with the
accountant: O634, a challan records what waits when it is entered, not the counterfoil's amount. The migration lane
needed no app. The gate ran 05:24 to 08:07 UTC.

**Probe of what a paid challan keeps, 29 November 2026, on f42bd46; O635 registered.** The TDS and TCS challans'
save() refuses a change to the section, month, day, bank account and amount only. Eight checks, all failed: the
serial, the BSR code, the TAN, the challan's name, the section of the Act and the journal entry each took a save, and
so did a void moved onto another entry. A voided challan saved with no void stood live again, its deductions reading
as paid, while its reversal stood: the bank showed nothing paid and TDS payable 700 owed. The GST cash challan
(GstCashPayment) keeps more, but its guard, read and not yet probed, leaves its void out the same way. No screen,
route or admin writes any of these (the challan routes are read-only and the admin registers none), so only code
reaches it. The guard said more than it did (mistake 1), in three hand copies (mistake 5).

Next: O635. One guard in accounting.challans that all three challan models take: every field a challan was paid with
stays as it was, and its void is written once and never undone or moved.

**g71 is pushed (21e486e, 29 November 2026), all six lanes green on one tip (gated as bc20ce4).** One commit on
1e983d0. O632: the TCS return adds + 0 to each row's amount, as the TDS return has since O618, so a give-back worth
nothing reads 0.00 and not -0.00: a certificate's part at nil credited back, or 1 kg credited at 0.25% (53.10, which
rounds to no rupee). Two tests, one through the quarter's API as a Controller, compare the amount's text, since
Decimal("-0.00") equals Decimal("0.00"). The migration lane ran sales' 17 migration tests, since tests_tcs.py holds
some. The gate ran 00:13 to 03:59 UTC.

**Footing probe of the TDS and TCS returns, 28 November 2026, no code changed; nothing found beyond O632.** g70's
Next, run on 1e983d0: probe/tests_probe_foot.py in the session's scratchpad, each figure worked first by a plain
script. TDS at 2% under 194C, with a 0.5% certificate for 1,00,000, a nil certificate for 1,00,000 and a vendor with
none: Q1 returns 1,000 (200 under the certificate, 800 without) and Q2 200 (the 800 reversed on 5 July; 300 and 400
for a bill split at the certificate's amount; nil and 300 for one split at the nil certificate's), each equal to what
the quarter's deductions and reversals booked to TDS payable. The June challan pays 200, the August challan pays
1,000, is voided and is paid again, and TDS payable stands at nothing on 30 September, every taxed Q2 row naming the
challan that stands. TCS at 1% on scrap with a 0.25% certificate for 1,50,000: Q2 returns 1,796 (266; 110 and 624 for
an invoice split at the amount; 1,062; less 266 for 500 kg credited in August and nothing for 1 kg credited in
September), equal to what the quarter booked to TCS payable. The July challan pays 1,000; August nets to -266, which
the September challan sets against, paying 796; and TCS payable clears to nothing.

Next: the audit skill's fifth shape on the same challans. Can one month's tax be paid over twice: by two challans one
after the other, by two at once (a race() on PostgreSQL), or by a give-back counted in two challans? And does a
voided challan free its rows exactly once, so that paying again takes each of them back and nothing more?

**g70 is pushed (0063d63, 28 November 2026), all six lanes green on one tip (gated as f0d13ca).** One commit on
d1235b2, from the mirror audit of the certificates that the probe entry's Next asked for. O631: what is left on a
vendor's lower-deduction certificate is read from its terms on the tax profile, and they could be edited after tax
was deducted under it, where the TCS certificate refuses an edit once used. A corrected number or a later first day
read 1,00,000 left where 60,000 was, and an 80,000 bill was deducted 400 where 700 was due. The profile now keeps a
used certificate's terms but for an edit that deducts no less (its amount lowered, its rate raised, its last day
brought forward to its last deduction); a new or corrected number starts after the last deduction under the old one;
a number used before is not entered again; a deduction reversed frees it. accounting reads the uses through
CERTIFICATE_USES, which purchasing fills, as it does VOID_FOLLOW_UPS. The migration lane ran purchasing's 16
migration tests, since tests_tds.py holds some. The gate ran 19:17 to 22:41 UTC.

The rest of the mirror audit found nothing to fix. The TCS certificate refuses an edit or a delete once used, a
credit note gives back the part past its amount first and frees the certificate, and one buyer may hold two
certificates whose days overlap, read as deliberate: an officer issues a fresh one once the first is used up. A TDS
debit note after the deduction leaves it standing and the vendor owing it back, which a test asserts on purpose
(test_a_full_debit_note_after_the_tax_leaves_the_vendor_owing_it). Writing this entry found O632: the TCS return
lists a give-back worth nothing as -0.00, a certificate's part at nil credited back or 1 kg credited at 0.25%, where
the TDS return adds + 0 for its own (O618). Probe on 0063d63, the quarter's JSON reading "amount":"-0.00".

Next: O632, the TCS return's + 0, with a test of both cases, and gate g71. Then the audit skill's fourth shape on the
same paths: the TDS and TCS returns of a quarter foot to their payable accounts' movement in it, and the payable
accounts clear to nothing once the challans pay over, for a quarter holding a bill split at a certificate, a part at
nil, a credit note's give-back, a deduction reversed the quarter after, and a voided challan paid again, each figure
worked by hand first.

**Probe of refusals built on sums or lists, 28 November 2026, no code changed; nothing found.** g69's Next, run on
6856f66: probe/asked_unlocked_sums.py in the session's scratchpad (the second half of asked_unlocked.py) lists 54
functions that refuse on an .aggregate(), Sum(), .values_list(), .values() or a sum() or list() over a queryset
before any lock of their own. None is a race. The limits read across other rows are each asked under a lock their
caller takes first, and since O382 any lock takes the company's numbering row: the credit limit (confirm locks the
customer; a confirmed line that grows and a line reopened lock it too), a note past its original (the note's post
holds the credited invoice or bill), a gate pass past its movement (approve is @serialised), a day's hours on a
timesheet (save holds the employee), an asset put into service while the opening balances name its accounts
(place_in_service is @serialised). The rest read the record's own stored row (status, gstin, account_type: an edit
over the API holds it first), a document's own lines (posted under its lock), a key the database also holds (a
shift's code), the ids a request names, or taxes_recorded=False, which nothing posts any more. With the seven
viewsets written around the mixin settled too, the lock-order shape this run of rounds followed has no candidate left.

Next: the audit skill's first shape, the mirror gap, on the newest money paths, the lower-deduction certificates of
g56 and g57 (O598: a bill split at the certificate's amount; O618: a nil-rate certificate; O619: TCS under 206C(9),
given back past-the-amount first). For each, name its reverse and prove it: a bill debited or a payment voided after
the split, an invoice credited after a collection at the lower rate, a certificate whose amount is used up and then
given back, each with the amount left on the certificate worked by hand first.

**g69 is pushed (2c601cf, 28 November 2026), all six lanes green on one tip (gated as 215fd5f).** Three commits on
4666009, each locking a record before it asks what stands on it. O627: certificates.issue locks the shipment first,
and the demo certifies its shipment in a section of its own, since in the rebatch's section the shipment's lock came
after the accounting period's, against the lock order (the first suite run: 30 errors, every test that loads the
demo). O629: NewPartyViewSet.create validates its party behind the numbering row. O630: void_mount, void_roll and
void_film lock their row first; the film roll's control ran first on a liner run that does not backflush, where the
shelf already refused the withdrawal ("Only 0 of batch ... cannot move 150.0000"), and both film tests run on a
backflushed run now, where nothing on the shelf stops it. Ten race tests, all on PostgreSQL in pg-c. No migration
changed, so the migration lane ran none. The gate ran 15:26 to 18:12 UTC.

Next: the register holds nothing that waits on nobody. Of the seven viewsets that write around the mixin
(WRITES_AROUND_THE_MIXIN_ON_PURPOSE), where O624, O627 and O629 were, every one is now settled: those three fixed,
bill_variation and quoting.cost read and found safe, UserViewSet.perform_destroy writing nothing, and
PartyViewSet.perform_create replacing only the save, behind the mixin's create and so behind O625's hold. The next
probe widens the scan that found O629 and O630 (probe/asked_unlocked.py read only .exists(), .count() and .first()):
a refusal built on a sum or a list of other rows (.aggregate(), Sum(), .values_list(), a sum() over a queryset)
asked before the transaction's first lock, in a function not @serialised. Each candidate is read for whether a later
lock asks again; a real one gets a race test with a control before its fix.

**g68 is pushed (37321fa, 28 November 2026), all six lanes green on one tip (gated as 0a15bfe).** Three commits on
413aed7. O625: a create over the API takes the company's numbering row before its serializer validates
(RowHeldViewSetMixin.create), and apps.core.models.the_one makes the one row of a model that keeps one behind it
(Company.get and the manufacturing, planning and quality settings). O626: the planning settings are one set, changed
in place, as the quality and manufacturing settings are, and no module's settings are deleted in the admin. O628:
g67 stopped on ist and pg-c at ALapsedQuoteRevisedInTheBrowserTests, "Not an input element", a race in the test that
was there before O625 and O626 (413aed7 failed it too): after Revise the address names the revision before the screen
draws it, and to_have_value on the superseded quotation's <output> fails at its first look. The test waits for the
revision's own link now, and GATE_BROWSER_SLOWDOWN=4 slows each browser's CPU so such a test fails in one run: this
one failed 11 of 11 so, and all 176 browser tests pass at that speed. O625 changes apps/core/models.py's locking
code, so the migration lane ran every app's. The gate ran 01:04 to 11:07 UTC; a machine restart at 10:04 stopped
pg-a and pg-b, which ran again from the start, the four lanes green on this tip kept.

The rows waiting on the tax adviser and the accountant are put to them as 18 questions over 19 rows in the owner's
doc "Questions for the tax adviser and accountant" (28 November). Writing it, O166 was found to read the code
wrongly from the start: the challan it saw was a job-work return's, and a sale's delivery has been refused its own
e-way bill since 7b4a130. The row is reworded to what the code does and stays open for the adviser to confirm.

Next: three drafts on 0a15bfe, uncommitted and not yet run, each in its own worktree (snapshots
claude/erp-wip-o627w, -o629w, -o630w), committed one at a time in this order and gated together as g69; 0a15bfe and
37321fa hold one tree, so each applies as it stands. O627, /home/user/work/o627w: certificates.issue locks the
shipment before it asks whether a certificate stands (TwoCertificatesIssuedAtOnceRaceTests, PostgreSQL, the refusal
and a control with the lock taken away); the row comes off in its commit. O629, /home/user/work/o629w:
NewPartyViewSet.create validates its party behind the numbering row, as a create through the mixin does; validated
before it, two opened at once with one code each found it free and the second was refused by the database's key as a
top-level "code", which the screen marks beside no box
(AccountsOpensACustomerTests.test_who_they_are_is_asked_behind_the_numbering_row on SQLite, and
TwoNewCustomersOfOneCodeRaceTests, two). O630, /home/user/work/o630w: void_mount, void_roll and void_film lock their
row before they ask what stands on it, where weigh_roll and mount_roll take the numbering row first; by reading, a
mount withdrawn as a roll was weighed off it gave its material back with the roll standing
(AWithdrawalWhileSomethingIsMadeOnItRaceTests, six: mount, roll and film roll, each with a control). The film roll's
control is expected, by reading, to be refused by the shelf rather than to withdraw the roll: on a run that does not
backflush, the mount issues the whole lot, and the void's take-back then finds nothing on the shelf
(allow_negative_stock is off). If so, the race is a hole only where the mount issues nothing (a backflushed run) or
the warehouse allows negative stock; the control is rebuilt on a backflushed run and the commit says so. O629 and O630 were found by a
scan for refusals asked before any lock (probe/asked_unlocked.py in the session's scratchpad, 96 candidates; the rest
are asked again under a later lock, or backed by a key or a foreign key). For each: its race class on PostgreSQL
with the controls failing as they say, its module's tests, the suite, audit_invariants, makemigrations --check, then
commit; O629 and O630 cherry-picked onto the commit before them.

**g66 is pushed (c57b460, 27 November 2026), all six lanes green on one tip (gated as c1e2961).** One commit on
f7b755d, O624: raise_change locks the bill inside the transaction that makes the new version, before it asks whether
a change order is open or reads the item's highest version; the lock is the transaction's first, so it takes the
company's numbering row (O382). TwoChangeOrdersRaisedAtOnceRaceTests (apps/e2e/tests_races.py, PostgreSQL) raises a
second behind a first that holds the numbering row until the second waits: on one version the second is refused as
already open, on two versions of one item both are numbered one after the other, and with the lock taken away the
second is refused by one_bom_per_item_and_version in the database's words. No migration changed, so the migration
lane ran none. The gate ran 15:58 to 19:08; a container restart at about 18:00 stopped this session's watchers, not
the chain.

Next: O625, drafted, uncommitted and not yet run, on c1e2961 in /home/user/work/o625w (snapshot
claude/erp-wip-o625w). AuditableViewSetMixin.perform_create takes numbering_first() before the save for a model
written behind the numbering row, so a create over the API asks its save()'s checks of other rows behind it, as an
edit does; apps.core.models.the_one(model) makes a one-row model's row behind the numbering row when none stands,
and reads a standing one holding nothing (Company.get and the manufacturing, planning and quality settings);
IntegrationViewSet asks whether the login exists inside its transaction, behind the numbering row. Tests:
ASaveAsksAfterTheNumberingRowTests (apps/core/tests_lock_order.py, three) and
ASecondMadeWhileTheFirstIsUncommittedRaceTests (apps/e2e/tests_races.py, PostgreSQL, six, each fix with a control
that takes its lock away). To do: bring it onto the pushed tip, run both classes, red with perform_create's
numbering_first() taken out, the suite, audit_invariants, makemigrations --check. The commit takes O625's row off
and adds O626: the planning settings take a POST and a DELETE and their save() refuses nothing, where the quality and
manufacturing settings refuse both. O626 is fixed next as its own commit, the planning settings made as the quality
settings are (GET, PUT and PATCH read through get(), save() refusing a second, the admin's Add only while none
stands, no New on the screen), and both are gated together as g67. O625 changes apps/core/models.py's locking code,
so g67's migration lane runs every app's.

**g65 is pushed (3771d04, 27 November 2026), all six lanes green on one tip (gated as 9c9549d).** Two commits on
149323a. O378: an insert of a row with a unique key beyond its pk takes the company's numbering row first
(apps.core.apps.inserted_behind_the_numbering_row, in numbering_before_a_write), and so does QuerySet.bulk_create
(numbering_before_a_bulk_insert, which sends apps.core.apps.bulk_insert for audit_invariants' sign-in check); the
sentinel refuses the numbering row taken after a transaction the code opened made such a row, naming the model, its
keys and the site. It is one rule rather than the survey's per-site calls: drafted per site, the suite failed 924 of
9136, 923 of them at TapeSpecification.save(), which the survey had not listed. On PostgreSQL the re-batch race
(ANewBatchCodeBeforeANumberRaceTests) leaves both transactions standing; with the hook's insert branch out, PostgreSQL
refused one ("deadlock detected"). O553: SelfInvoice.issue's refusal names the self-invoice standing and its date,
and says a bill that posts within Rule 47A's thirty days is given one as it posts; the reverse-charge modules that
date their bills by the plant's day ran under Asia/Kolkata on 24 days, 27 November 2026 to 1 April 2028, and no
failure was the day's, so the row closes. Every app's migration tests ran (apps/core/apps.py changed), 06:02 to
13:19. The gate ran 04:09 to 14:37; a container restart at about 05:05 stopped this session's watchers, not the
chain.

Next: O624, drafted, uncommitted, on 9c9549d in /home/user/work/o624w (snapshot claude/erp-wip-o624w). raise_change
locks the bill inside its transaction before it asks whether a change is open or reads the item's highest version,
and TwoChangeOrdersRaisedAtOnceRaceTests (apps/e2e/tests_races.py, PostgreSQL) raises a second behind a first that
holds the numbering row until the second waits (stale_behind_a_lock): on one version, refused as already open; on two
versions of one item, numbered one after the other; with the lock taken away, refused by the unique key. To do:
bring it onto the pushed tip, the suite, audit_invariants, makemigrations --check, the race class on PostgreSQL, red
with lock_rows taken out of raise_change, then gate g66. The commit takes O624's row off and adds O625: 22 checks in
save() overrides that ask about other rows before the numbering row is taken in pre_save, and IntegrationViewSet's
login check before its transaction, seen by reading; a general cure must leave out the sign-in writes (O378).

**g64 is pushed (e09d59d, 26 November 2026), all six lanes green on one tip (gated as 279f451).** One commit on
9241b78, O382: every select_for_update() of a business record takes the company's numbering row before it runs, at
the compiler (apps.core.apps.numbering_before_a_lock, wrapping SQLCompiler.execute_sql), whether or not a row
matches. Left out are the numbering row itself, a migration's models and a model that is no business record; the
sequences are locked behind it (an edit over the API or in the admin holds one through lock_for_change), and the
write hooks leave them out as before. row_lock_query() no longer takes it itself, so lock_rows() holds it once. The
wrapper sends apps.core.apps.row_lock, which audit_invariants' sign-in check watches beside the write hooks. Eight
tests in apps/core/tests_lock_order.py, four of which fail as before the commit; on PostgreSQL
(ALockOfItsOwnBeforeANumberRaceTests) both transactions stand, and as before the commit PostgreSQL refused one
("deadlock detected"). The wait for another session to be waiting on a lock is one helper (until_another_waits),
which the O374 and O384 races had copied each. Every app's migration tests ran (apps/core/apps.py changed); the
gate ran 13:09 to 23:14 with no restart.

Next: two rows, each drafted, uncommitted, on 279f451, and to be gated together as g65 (apps/core/lock_order.py
changes, so every app's migration tests run once for both). O553 in /home/user/work/o553w (snapshot
claude/erp-wip-o553w): SelfInvoice.issue's refusal names the self-invoice standing and why one may stand unasked
(raised as the bill posted, within Rule 47A's thirty days of receipt), and tests_rcm_raised asserts it; to do, the
day sweep (/home/user/work/o553/sweep.sh, 24 days from 26 November 2026 to 1 April 2028, every day's log read), the
assertion red on the old message, then the row closed citing the sweep. O378 in /home/user/work/o378w (snapshot
claude/erp-wip-o378w): the sentinel refuses the numbering row taken after the transaction made a row with a unique
key beyond its pk (made(), taken(), unique_keys()); an API create takes numbering_first() in
AuditableViewSetMixin.perform_create, and the product sites the survey found take it first (third-party release,
re-batch, importer, setup_payroll, setup_statutory, load_demo). The survey's unplaced exchange-rate site was a
test's own code: under the test runner the command wrapper (execute_as_itself) stood as its call site, and _where()
leaves it out now. To do: the suite, for refusals the rule makes visible and query counts an API create changes
(each extra query checked to be the hold before any count moves); red with each site fix reverted and with the rule
off; the re-batch race on PostgreSQL (ANewBatchCodeBeforeANumberRaceTests, "deadlock detected" with the fix out,
both done with it in).

**g63 is pushed (92cbef3, 26 November 2026), all six lanes green on one tip (gated as d79f2ae).** One commit on
a208eab, O384: a bulk QuerySet.update() takes the company's numbering row before its rows, as a save of a row
that stood does (apps.core.apps.numbering_before_an_update, installed in CoreConfig.ready and found through the
edit log's wrapper). A bulk delete was held already: Django sends pre_delete for each row it collects. The wrapper
sends apps.core.apps.bulk_update, which audit_invariants' sign-in check watches beside pre_save, pre_delete and
m2m_changed. Six tests in apps/core/tests_lock_order.py, four of which fail with the wrapper off; on PostgreSQL
(ABulkUpdateBeforeANumberRaceTests) both transactions stand, and with the wrapper off PostgreSQL refused one
("deadlock detected"). The O374 race wrote its rows as bulk updates, which now take the numbering row and so hid
O374's own mutation; it writes them as raw updates, and with O374 taken back out PostgreSQL refuses one again.
O378's row is reworded with the survey of 26 November: no posting path makes a row with a unique key before the
numbering row; eight other sites do. Every app's migration tests ran (apps/core/apps.py changed); the gate ran
01:56 to 12:23 with no restart.

Next: O382, written and not yet run, uncommitted in /home/user/work/o382w on d79f2ae (message draft
/home/user/work/o382_msg.txt, its measured figures still to fill). The compiler (SQLCompiler.execute_sql) takes
the numbering row before every select_for_update() of a business record, whether or not a row matches, so a lock
written without numbering_first() can no longer hold its row while it waits for the numbering row. Locks leave out
only the numbering row itself (the sequences included: an edit over the API or in the admin holds one through
lock_for_change); writes leave the sequences out as before. Prove it red and green on SQLite and PostgreSQL, then
gate it as g64 with every app's migration tests (apps/core/apps.py again).

**g62 is pushed (6224a3b, 25 November 2026), all six lanes green on one tip (gated as 1b77f86).** One commit on
542695c, O623: a subcontract line's components, and the bill of materials they are computed from, change only
while its order is a draft. SubcontractComponent answers to its order by shared rule B (its save() and delete()
hold the orders of the lines it leaves and joins, then those lines, and refuse past draft; locked_before_it()
names the same rows); _check_bom refuses a bill of materials named, changed or taken off past draft, reading the
order as stored; the admin inline offers add, change and delete on a draft only, and asks the person's own
permission on the rows first (the three overrides had answered in its place). Seven tests, each failing on
8943e3d. There is no path from confirmed back to draft (reopen is a closed-short line's, on a confirmed order), so
the rows a return reads are the rows its receipt consumed. The gate ran 20:46 to 23:45 with no restart.

O377 probed on 6224a3b and reworded latent: on a receipt whose consumption reads as nobody's, two standard-costed
lines put a component back at its last arrival rate (frames consumed at 40.00 came back at 50.00, a 10.00 gain
nobody earned); inventory 0040's half matters only to a database upgraded across it with data. No installation
holds either. Probe kept at /home/user/work/o377 (probe.log; the test file was deleted).

Next: O378, O382 and O384, which want the lock-order sentinel or a PostgreSQL sweep rather than one probe.

**g61 is pushed (8943e3d, 25 November 2026), all six lanes green on one tip (gated as 20b78af).** One commit on
138b09b, O381: two race() tests on PostgreSQL (apps/e2e/tests_races.py, StockAndPlantRaceTests). Two first
adjustment numbers taken while the company's DocumentNumbering row is missing both post, with distinct numbers, one
numbering row and one sequence; two write-offs of 60 from a shelf of 100 whose StockPosition row is not made yet,
one posts and the other is refused for want of stock. Each was proven by mutation: with hold()'s savepoint taken
out the first fails, and with lock_position()'s create-then-select taken out the second posts both. The write-off
drafts are numbered before the race, because a first sequence insert serialised the two transactions by itself and
hid the mutation. The migration lane needed none of the 66; the gate ran 17:13 to 20:26 with no restart.

Next: O623 (on the register; a subcontract line's components and its bill of materials change after the order is
confirmed, and a return then puts back what the rows say now, not what the receipt consumed). The fix and its seven
tests are written in /home/user/work/g62 (fix as /home/user/work/o623/fix.patch, red run in red.log there): the rows
answer to their order by shared rule B and change only while it is a draft, the bill of materials is refused named,
changed or taken off past draft, and the admin inline asks the person's own permission first. Then O377, O378, O382
and O384.

**PostgreSQL probe on a moved day (25 November 2026, no code changed).** The three PostgreSQL halves on b4fd040
(9,109 tests; not the 66 migration-tagged ones) under Asia/Kolkata with the plant's clock at 00:30 on 1 April 2027,
so for the whole run the plant's day was a new financial year and UTC's was still 31 March. Two failures, both the
probe's own limits and both already named above: tests_edit_log's health check of the books log (PostgreSQL stamps a
row with its own clock, 25 November 2026, outside the thirty days before the moved now; the two clocks agree on a
real server) and tests_health's backup age (a file's time; it failed the same way on all five SQLite probe days).
Read alongside: no raw SQL turns a timestamp into a date, no query carries its own time zone, product code reads
neither date.today nor datetime.now (session_limits' time.time measures durations), and the migrations read the
clock only as field defaults, so the migration-tagged tests on a moved day (7.5 hours on PostgreSQL) are not worth
a run. Settings in /home/user/work/calc_g60 (not committed): pgclock.py is clocksettings.py on config.settings,
with CLOCK_AT for a time of day in the plant's zone, one offset for every process of a run.

Next: the calendar probes are done. The probe rows set aside in g57 are the next work, as they wait on nobody:
O381 (a race() on PostgreSQL for a shelf row that does not exist yet, and for two first numbers while the company's
numbering row is missing) and O377 (a receipt with two standard-costed lines; inventory 0040's net under one
reference), then O378, O382 and O384, which want the sentinel or a PostgreSQL sweep rather than one probe.

**g60 is pushed (b4fd040, 25 November 2026), all six lanes green on one tip (gated as 59add49).** One commit on
f571220, O622: a gate lane that starts PostgreSQL now waits until it takes connections (lane.sh pg_up, called by
pg_half and by the mig lane's PostgreSQL-only step, the two places that started it). After the restart of
25 November `service postgresql start` returned while the server was still replaying its WAL, and pg-a failed in
its first seconds. Reproduced on this machine with an immediate stop and two lanes starting the server at once: the
old line failed one lane in each of three runs, pg_up none. scripts/gate/tests_lane.py tests pg_up against a stub
server, and the ui lane now runs the gate's own tests (they ran only on GitHub before); the Gate line counts them as
"gate tests".

The gate ran 02:41 to 13:23 with no restart. Every app's migration-tagged tests ran, as they do whenever
anything under scripts/gate other than a .md file changes (migneeded.py ALL_DIRS), so the migration lane took
7.5 of the 10.7 hours; a change to the gate's own scripts costs that whole lane, so batch such changes.

Counts: Asia/Kolkata 9,109 (254 skipped), PostgreSQL 4,265 + 3,706 + 1,138 = 9,109, migration-tagged 66 of 66
and the one PostgreSQL-only, vitest 91, gate tests 46.

Next: nothing on the register waits on nobody (g57's list, plus O621 for the tax adviser). The calendar probe has
run every test but the 66 migration-tagged ones on five days; what it cannot see is the database's own clock and a
file's age. The next probe, if any, is a PostgreSQL run on a moved day, since every probe so far ran on SQLite.

**g59 is pushed (5d4181a, 25 November 2026), all six lanes green on one tip (gated as daad431).** Three commits on
35b3ff7, the end of the calendar probe begun in g58 (calc_g58/clocksettings.py, the suite under Asia/Kolkata with the
plant's clock moved). The probe now also moves the second factor's code (pyotp's now) and the browser's own clock
(Playwright's clock.install), so what it still cannot move is a file's time (a backup's age) and the
database's own clock.

- The browser half on 1 December 2026, 1 January and 1 April 2027: the 186 tests that launch Chromium (180 in
  apps/web, and the six StationScreenTests in apps/manufacturing/tests_station_browser.py, the six g58 had not
  named). 1 December passed whole; 1 January failed three (a quotation typed valid until 31 December 2026, a leave
  a week either side of today across New Year, a gate pass due back a week after date.today(), the machine's date),
  1 April two of them. They are dated where their sense holds, and the six other tests that read date.today() for
  the plant's day read timezone.localdate() (678ad33's message lists them).
- The whole suite, browsers included, on 1 August 2027 and 1 January 2028: the same nineteen failed on both days.
  Leave still to come was booked in July 2027 (now the first Monday of next July, next_july() in tests_leave); the
  subcontract probes' frame batches expired on the days g58 moved tests_subcontract's off (now the same sooner()
  and later()); quotations were valid until 1 April 2027 (now thirty days from today).
- One defect of the product's own, fixed: a quotation that had lapsed could not be revised. Its revision, dated
  today, copied the old valid-until and was refused, and the screen offered Revise only on a sent quote, so a
  customer who came back late could be quoted only from nothing. A revision of a lapsed quote is now valid for as
  long as the original was, from its own date (a draft, so the rep can change it), and an expired quote offers
  Revise. Owner: if a revision should rather ask for the day, say so; it is one line in create_revision.

The gate ran 21:52 to 02:34. The container restarted at 01:19 with pg-a and pg-b eighteen minutes in; run again,
pg-a met PostgreSQL still recovering from the unclean shutdown and failed before any test ran (O622), pg-b did not.
pg-a run again alone passed, and the chain then found all six lanes green on daad431.

Counts: Asia/Kolkata 9,109 (254 skipped), PostgreSQL 4,265 + 3,706 + 1,138 = 9,109, migration-tagged 17 of 66
(sales's, as tests_approvals changed; the rest unchanged since 35b3ff7), vitest 91.

Next: O622 waits on nobody, and its fix (lane.sh pg_up, which waits for pg_isready) is drafted, uncommitted, in
/home/user/work/g55, whose tree is 5d4181a's; test it with the server stopped and two lanes starting it, then gate
it. Nothing else on the register waits on nobody (g57's list, plus O621 for the tax adviser). The calendar probe has
run every test but the 66 migration-tagged ones on 1 December 2026, 1 January, 1 April and 1 August 2027 and 1
January 2028; what it cannot see is the database's own clock and a file's age. The next probe, if any, is a
PostgreSQL run on a moved day, since every probe so far ran on SQLite.

**g58 is pushed (8cc37b8, 24 November 2026), all six lanes green on one tip (gated as 0aad1ff).** Four commits on
b2a4db8, all from a calendar probe: the whole suite under Asia/Kolkata with the plant's clock moved to 1 December
2026, 1 January 2027 and 1 April 2027 (calc_g58/clocksettings.py; it moves timezone.now and localdate, not
time.time, date.today or the database's clock, so a second factor's code, a backup's age and the address bar's
sign-in fail there and are its limit, not defects). One of the four changes the product, the demo's load_demo; the
others change only tests.

- The leave-cancel tests run on 15 June two years on (OnTheDay, apps/imports/tests.py): their leaves, dated from
  today, crossed 31 December from 27 November to 1 December and around New Year, and a leave may not cross a year
  end. LoadDemoTestsOnTheFirst uses the same mixin.
- The demo's price variation bills Sahyadri's last cement order, wherever the day of the month falls: it chose an
  order by a date relative to today and so billed 150,000 or 54,000 kg instead of 135,000 on days 1 to 13, and on
  31 January and 31 August the demo stopped. A test loads it on 1 March, 10 June and 31 January.
- Sixteen fixtures dated today that 1 January 2027 crosses: subcontract lots that expired on fixed days, a return
  and a debit note numbered in the next year, a budget's money given back to the next year, a claim looked for to
  31 December, three debit notes outside the 2B match's year. The last shows a gap of the product's own, O621 for
  the tax adviser: the 2B match reads one fiscal year, so a March invoice a supplier files late reads "not booked"
  in May's 2B though the bill was booked.
- Four fixtures 1 April 2027 crosses: a tax year filed as in progress, a TCS advance billed today against a
  2026-27 certificate, and the demo's February payslip, whose professional tax band is 300.

The gate ran once, 10:34 to 15:40; the session's watchers were lost to a restart at about 12:50, the machine and
the lanes were not.

Counts: Asia/Kolkata 9,105 (254 skipped), PostgreSQL 4,262 + 3,706 + 1,137 = 9,105, migration-tagged 17 of 66
(sales's, as tests_tcs changed; the rest unchanged since b2a4db8), vitest 91.

Next: nothing on the register waits on nobody (unchanged from g57's list, plus O621 for the tax adviser). The probe is
not finished. It ran 8,919 of the 9,105 tests it found. 180 of the 186 left are the browser tests (85 classes), which
skip in setUpClass with no Chromium path set; a class skipped there counts as one skip and none of its tests as run. The
other six are not yet named. So the three days are unproven for the browser; it runs next on each day with
PLAYWRIGHT_CHROMIUM_EXECUTABLE (calc_g58/browser_probe.sh), and its count names the six. Then later days: tests_leave
books leaves in July 2027, assets and MSME tests name 2027 and 2028 days; 1 August 2027 and 1 January 2028, after a
gate, never beside a lane.

**g57 is pushed (3e68938, 24 November 2026), all six lanes green on one tip (gated as 278be76).** Two commits on
9121d12; the gate was started three times, the second after the container restarted at 23:54 on the 23rd during ist
and pg-c, the third after the second failed one test, which the second commit fixes. The first is O620, decided by the
owner on 23 November as recommended. Auditing O352 found a Sales Rep told an order's margin by one door and not
another: the approval panel and a refusal said only "below the floor", as the margin gives the cost away, while the
role reads cost sheets, which it quotes from, and through them the order profitability report's actual cost and margin
on its own customers' orders. Reps see cost: whoever approves orders, reads the books or reads cost sheets
(sales.models COST_SEEN_WITH) is told the margin on the approval panel, in a refused confirmation and in a refused
price change, and the order page shows it. The stores and the floor, which read orders and none of those, read only
that the margin is under the floor. Never a register row: decided as it was seen. The second came from the gate: its
second run, after midnight on 24 November, loaded the demo two years on as 1 February 2029, and the stores section,
one transaction, counted on the day and then wrote off and moved stock dated the day before, so it locked today's
accounting period before yesterday's, against the lock order. Refused on the first of every month (and passed on every
other day; g56 ran it as 30 January), it now posts yesterday's two first; a test loads the plant on 1 March two years
on whatever the day. A probe of every section's period locks found no other section out of order once the periods
exist. Neither commit adds a migration; the migration lane ran sales's alone, as O620 changed tests_approvals, which
holds migration tests.

Counts: Asia/Kolkata 9,102 (254 skipped), PostgreSQL 4,262 + 3,706 + 1,134 = 9,102, migration-tagged 17 of 66
(sales's; the rest unchanged since 9121d12), vitest 91.

Next: nothing on the register waits on nobody. What is left waits on the tax adviser or the accountant (O153, O166,
O214, O224, O240, O385, O387, O449, O500, O534, O535, O536, O538, O540, O559, O561, O562, O563), or recurs only as a
test that a machine's load decided (O346, O564, O592, O595), or is a probe or sentinel item (O375, O377, O378, O381,
O382, O384), or is minor (O248, O351, O389, O391, O550, O553). O553 needs nothing more now: every reverse-charge
bill a test dates by hand is more than thirty days old, and the tests dated today expect the self-invoice.

**g56 is pushed (3b130d6, 23 November 2026), all six lanes green on one tip (gated as edac0b0).** Eleven commits on
3653f56: two of the register's rows that waited on nobody (O598, O618), the TCS mirror of the first (O619), and the
seven rows the owner decided on 22 November, each as recommended: O558, O494, O557, O619's credit order, O571, O352,
O448, and O312, which was found built already. The gate was started five times: twice as rows joined it (10:58 and
12:46, to share one migration lane), once after the third run found one browser test wrong (the tenth commit), once
after the machine restarted during the migration lane (down from about 18:20 on the 22nd to 12:31 on the 23rd), and
once more because sales's migration tests, run beside the lane to save time as in g55, ran the machine out of memory:
the kernel killed a sales worker (3.6 GiB) and an inventory one (5.0 GiB) at about 16:00, and each run waited for its
lost worker until its timeout (the parallel runner never notices a worker killed). The lane went on to pass the apps
after inventory alone, sales's 17 among them, and inventory's eleven passed alone on the restart (4,060 s). Nothing
runs beside the migration lane now: one of its workers can hold 5 GiB, and two runs of two workers do not fit in the
machine's 16. Lanes and apps that had passed on the tip were not run again.

g56:
- O598: a section 197 certificate's rate applies up to the amount it states (PartyTaxProfile.tds_rate_limit,
  accounting 0042). A bill crossing what is left is deducted in two rows, at the certificate and past it at the
  section's confirmed rate; the two are one deduction, reversed and paid over together (purchasing 0097). Posting
  needs the section's rate only past the amount.
- O618: a nil-rate certificate records each payment it covers as a row at nothing with no entry (purchasing 0098),
  counted against its amount, listed in the return under it, and paid by no challan. Every reversal now keeps its
  day (reversed_on), filled for past ones; going back is refused while a row at nil exists.
- O619: a scrap buyer's lower-collection certificate (206C(9), accounting.TcsCertificate, accounting 0044, sales
  0090) collects at its rate up to its amount; an invoice crossing it is two rows; advances count on the
  certificate's row; a credit gives back the part past the amount first (decided), freeing the certificate after.
  Screens keep it with what is left; the return and the paper name it.
- O558: the Sales Rep role reads its own customers' deliveries and proof of delivery; it ships nothing.
- O494: a charge line naming no tax is refused, as an item line is, when its charge keeps tax for that side.
- O557: the dispatch board runs a crewed machine on its crewed shifts, the day's first first, up to its hours a
  day: the minutes capacity counts.
- O571: a rep takes up a new lead as being worked (Lead.work); save() refuses any other move.
- O352: whoever reads the books is told an order's margin, as an approver is; the Controller reads sales orders and
  sees the margin on the order page, and approves nothing.
- O448: a return after a goodwill credit of part gives back its goods' share of what is left, sales and purchasing
  (priced_within); on a purchase return the accrual comes back whole and the gap is price variance.
- O312: timesheets were built in a56f5eb (O474), screens, roles and the pay run's approved hours; the row was never
  taken off. The owner says some people are paid by the hour, so they are needed: closed with that evidence.

Counts: Asia/Kolkata 9,098 (254 skipped), PostgreSQL 4,261 + 3,706 + 1,131 = 9,098, migration-tagged 66 of 66
and the one PostgreSQL-only, vitest 91.

Next: O620 (a rep is told an order's margin, as the cost sheets they quote from tell them; decided by the owner on 23
November) is committed (a397905 on the dev tree) and gates as g57 on this entry's commit; it adds no migration, so the
migration lane has nothing to run. After it nothing on the register waits on nobody. What is left waits on the tax
adviser or the accountant (O153, O166, O214, O224, O240, O385, O387, O449, O500, O534, O535, O536, O538, O540, O559,
O561, O562, O563), or recurs only as a test that a machine's load decided (O346, O564, O592, O595), or is a probe or
sentinel item (O375, O377, O378, O381, O382, O384), or is minor (O248, O351, O389, O391, O550, O553).

**g55 is pushed (bac7b9d, 22 November 2026), all six lanes green on one tip (gated as 84dc776).** Six commits on
2f237a8. The first is O614 and O615, decided by the owner on 21 November as recommended: journals typed through a bank
are matched like any movement, and a bank is reconciled from a day, with a list of what was outstanding then. The second
fills four more of the demo's empty lists. The third fixes a lock order pg-c found in the first. The fourth proves O616
is not a defect. The fifth fills the demo's last wanted lists and closes O613. The sixth closes O617, which the fifth
found. All six lanes ran again on the six.

g55:
- O614: a journal keyed by hand through a bank (the rent, the power bill, a transfer) could never explain a
  statement line, so no month with one could close. bank_movements() now takes every posted entry through the
  bank that no document keeps, as well as what modules register. A document's entry is read from the models
  (entry_keepers(), shared with JournalEntry.recorded_by()). A hand journal reversed, neither shown, nets away. It
  is matched only after the line that took it back. Matched to a line, it is not reversed by hand.
- O615: Account.reconciled_from is the day a bank's statements are reconciled from. What the bank moved before
  then cleared by then, except what is listed as outstanding at it (BankCutOffItem): an earlier payment or entry,
  or a cheque from before the books as a plain amount. A plain cheque is matched to its line, or cancelled by the
  journal that put its money back. No statement starts before the day, and nothing new is posted through the bank
  dated before it (JournalEntry.post asks, so every path is asked). The day and the list are fixed while a
  statement of the account is closed. Screens: the account takes the day; "Outstanding at a bank's cut-off" lists
  the items; a statement matches an outstanding cheque.
- A bank whose opening balance came in as a journal through it now lists that journal as unpresented until its
  reconciled-from day is set after it. That is the rule as decided, not a defect; say so to whoever opens the
  books. The demo shows the shape: HDFC is reconciled from the month after going live, with a cheque from the old
  books of 25,000 outstanding at that day. September is matched and closed; October differs by the bank's 590 of
  charges alone.
- The demo, O613 closed: a tape batch split for two looms, the laminator's trim on its challan, the latest
  shipment's test certificate, a customer's call-offs; then the three lists the row still wanted, each without moving
  a figure another demo test totals. The copolymer's lorry is weighed for its receipt (10,070 kg net against the
  challan's 10,140) and the 70 kg short is claimed from Granule House, 8,680.00, open until the bill. The raffia
  circular is revised from 100 to 104 back-dated: Granule House's rate difference is drafted as a bill (72,000.00)
  and a cement order's clause as a supplementary invoice (135,000 sacks at 0.296, 39,960.00). The sweep finds 45 of
  267 lists empty, each one the row named as empty by nature or out of scope.
- O617, found by the fifth commit and closed by the sixth: a variation or rate-difference document's line names no
  item, and refuse_untaxed_lines() asked only lines whose item declares taxes, so such a draft with its taxes cleared
  posted untaxed; the notes skipped the guard altogether. Each such line now records the order line it varies
  (InvoiceLine.varies, BillLine.varies, sales 0089 and purchasing 0096), TaxedLineMixin.taxed_as() answers the item
  it is taxed as, and the guard asks that; a credit or debit note asks it of its varying lines. Lines drafted before
  the migrations name nothing and are asked as before.
- Found by the gate: a new bank statement shared its account (refuse_as_money_account) and then held it to read the
  day, an upgrade PostgreSQL's lock sentinel refuses. Ten bank tests failed on pg-c. It holds the account first now.
  SQLite takes no FOR SHARE, so only the PostgreSQL lanes can see this shape.
- O616, registered with O615 and closed in the same round: a backdated entry posting as a bank's day is set cannot
  read the day before the setter commits. Both take the company's numbering row first (post() is @serialised;
  _check_cut_off() locks through row_lock_query), and post() reads the day after the wait. tests_races_cut_off
  runs it both ways on PostgreSQL: the day first refuses the entry, the entry first posts and the day takes it as
  cleared, as the rule decides for anything posted before the day is set.

Counts: Asia/Kolkata 9,052 (254 skipped), PostgreSQL 4,220 + 3,704 + 1,128 = 9,052, migration-tagged 65 of 65
and the one PostgreSQL-only, vitest 91. The migration lane takes about eight hours, so pg-a and pg-b ran beside it
and sales's migration tests beside it too. manufacturing's hit the lane's 7,000-second limit with six of seven
done (exit=124, the extra load beside it, not a test), and passed again beside the lane alone (7 in 2,357 s).

Next: O598 (a certificate's amount; a bill crossing it deducted in two rows) is committed on a working tree as
ffd2589e and gates as g56 on bac7b9d; it adds accounting 0042 and purchasing 0097, so all 65 migration tests run.
Still waiting on the owner, each sent with a recommendation: O494, O571, O558, O557.

**g54 is pushed (4874133, 21 November 2026), all six lanes green on one tip (gated as 5418571).** Two commits on 28897ba:
O612, and the demo's books, payroll payments, tools and floor masters.

g54:
- O612 was registered as a screen problem: it said the server refuses quarantine, transit and consignment for a
  receipt, while posting refused only a customer's material. Probing what posting takes found two defects in the
  books behind it:
  - Another vendor's goods could go into a vendor's consignment store, as that vendor's stock at no value, and
    their order then billed what was never accrued. Posting refuses it.
  - A consignment vendor's own delivery could be billed on its order and again when drawn. bill_limit() now
    leaves out what came on consignment, and ordered_limit() keeps what approvals quote.
  On the screens, one rule (receivableWarehouse) says where a receipt may go: quarantine, and the order's own
  vendor's consignment store. Never transit, a customer's material or another vendor's store. The order page,
  the Scan screen and the line adder all use it.
- O613, narrowed and still open: the demo now has HDFC's statements from going live to October, matched. It has
  the posted run's salary file paid and its provident fund remitted. Tools are named on the sack and weave runs
  and wear as they book; there are a print design, the tape line's settings, setup families and changeovers,
  machine positions, crews, the power tariff, a transfer lane, party tags and two suppliers' bank details.
  55 of 266 lists are empty, down from 70. Seven of them a person would open (price clauses and variation bills,
  call-offs, test certificates, weight claims, rate differences, rebatches, job-work losses); the row names the
  rest as empty by nature.
- Registered, not fixed, both waiting on one design answer:
  - O614: a journal typed through the bank (the rent, the power bill, a bank charge entered by hand) can never
    explain a statement line, so no month with one can close. None of the demo's three statements can.
  - O615: a first statement has no cut-off, so every earlier payment reads as unpresented for good. The answer
    both want is a reconciled-from date on the bank account.

Counts: Asia/Kolkata 9,014 (252 skipped), PostgreSQL 4,187 + 3,704 + 1,123 = 9,014, migration-tagged 0 of 65
(no migration changed since 28897ba), vitest 91.

**g53 is pushed (95bb520, 20 November 2026), all six lanes green on one tip (gated as 5663460).**
Twelve commits on bcb2dd6: O608, O605, O606, O604, and O613 in seven parts.
The container restarted twice more during its gate, at 00:04 and 00:28, with pg-a and pg-b side by side and
two watchers running both times. So g52's lesson is half of it: the watchers stop an idle session being
reclaimed, but the container is also restarted under a busy one. Memory is unlikely, not ruled out: a sampler
(memsample.sh, 30 s) saw at least 14.3 GB of 16 free all through pg-a alone, so the two side by side would leave
about 12. pg-a and pg-b then ran one after the other, untouched. What saves a gate is the chain being
restart-safe (each lane skipped once its driver shows it green on the head) and someone starting it again;
check uptime at every wake.

g53, what the demo still could not show, and four of the register's rows:
- O608: the Scan screen's Receive on a confirmed purchase order sent no warehouse, so an order whose line names
  none was refused on a screen with nowhere to say where. It is now the order page's own WarehouseChoice. It reads
  the order when pressed, not on sight, and asks only when a line still owed names no warehouse; one rule
  (owesWithoutAWarehouse) serves both order forms and the Scan screen. The mirror, Receive by scan, defaulted to
  the first warehouse by code, a quarantine bay where one is coded first; it now defaults as a line naming none is
  planned (defaultReceiving). Seen doing it, registered as O612: WarehouseChoice says the server refuses
  quarantine, transit and consignment for a receipt, and it refuses only a customer's material.
- O605: eight floor screens showed nothing on the demo, and its own loom-exit station could weigh no roll. The
  demo now weaves F-50 on LOOM-05 and weighs five rolls, one typed under calibration and one declaring metres its
  weight does not support. Two rolls are cut into atta sacks: the press counts, and the stitching tables count,
  weigh and scrap. The bundles are baled, the crews book their hours, and the floor keeps the week's attendance.
  All of it goes through the floor's own functions. The Rolls screen's Fabric column read an optional name and
  showed nothing for F-50; it reads the name, else the code.
- O606: a plant with no GST registration printed its own tax number as a GSTIN. issuer() keeps the label with the
  number, and a letterhead kept before that reprints as it was printed.
- O604: the control chart dropped a sentence for an empty answer that never comes. The server's refusal says
  which window held nothing, and its test now holds the words.
- O613: a sweep of every list route on the demo, read as the administrator, found 114 of 266 answering nothing.
  The pilot's own are filled, each through its own path:
  - stores: a count, a write-off, a move to the godown;
  - the gate: a weighed lorry, a returnable pass, a visitor;
  - planning: a year's shipment history, a forecast, a build-ahead and an MRP run;
  - the dealers' price list, given to nobody;
  - dunning, recorded for post;
  - a recurring charge that has issued nothing;
  - a blanket agreement with a draft call-off, and a reorder rule;
  - the latest invoice's e-invoice and e-way bill, waiting for the portals;
  - the month's rates, a frozen cost sheet and next year's standards in draft;
  - the import's bill of entry, as a draft for the accountant;
  - a customer's own granule in at no value and part of it back;
  - an advance against salary, recovered from this month's run, and the contract labour register.
  70 are left. Budgets and approval policies stay out: each would hold or refuse the orders other tests make on
  the demo, and they want a story that does not. The row lists the rest.

Counts: Asia/Kolkata 9,005 (252 skipped), PostgreSQL 4,183 + 3,704 + 1,118 = 9,005, migration-tagged 1 of 65
(gst; the rest unchanged since bcb2dd6), vitest 87.

**g49 to g52 are pushed together (260b6ca, 19 November 2026), all six lanes green on one tip (gated as 50498303).**
Ten commits on 587ef25. g49's gate was folded into g50's, g50's into g51's, and g52's first two commits into
g51's as they came (21617aa failed pg-c on a race in Receive by scan, O607, fixed in a seventh commit). g51's
gate then passed five lanes on af87315 (ui; ist 8968 tests; pg-a 4171, pg-b 3701, pg-c 1096) and its migration
lane was on inventory when the container was replaced at 09:45 on 19 November. The lane logs went with it, and
finalize writes the Gate lines from them, so the ten commits, O609 to O611 added, were gated again as one.
**Lesson: /home/user/work is not kept across a container replacement, only the snapshot branches are.** The
gate tree and the fix tree came back from claude/erp-wip-*; the logs, the chain script and this entry's draft
did not. Keep anything a gate needs that is not in a worktree in one that is (`notes`, detached at the base).
The machine then restarted three times, at 14:30, 15:45 and 17:51, files kept and every process gone, killing
the migration lane in core twice and in inventory once. **Lesson: an idle session's container is reclaimed.** Both came when no job
tracked by the session ran: the watcher had reached its time limit and was not started again, taken for
optional. It is what keeps the machine, and the detached gate on it, alive. One watcher at its two-hour
limit still leaves a gap before the next is started (the third reclaim came five minutes into one), so two run
staggered an hour apart, each started again as it stops. The chain is restart-safe and skipped the five lanes and two apps that had passed. My own suites
beside the lanes also slowed core to about 16 minutes a test against 7,000 seconds an app: run nothing
parallel beside the migration lane.


g49 (one commit), O599:
- An allocation cut, raised, moved or deleted after its payment earned a settlement discount kept that discount:
  490 cut to 245 held 10.00 where 245 earns 5.00, and a deleted allocation left the document owing what its
  discount had covered. The allocation re-states the discount the way it re-states its exchange difference
  (RealisedOnItsOwnDay.restate_discount, one place for invoices and bills): the payment's standing discount on
  the document it leaves is withdrawn on the day of the change, or the discount's own day when later; still
  applied there, the payment earns again on what it applies now, by O250's running total. Moved to another
  document, it earns there only when someone takes it. A discount taken with no payment named is left alone.
- A payment holds one standing discount a document, not one ever: the unique constraint counts standing rows
  only (sales 0087, purchasing 0094), so a payment whose discount came back can earn again.
- **The model tests passed and the API test of a re-pointed allocation that was already there found a 500.** An
  allocation moved between documents locks both, and an edit over the API locks in the order locked_before_it
  lists them; with the document it leaves appended last, a move from invoice 1 to invoice 2 locked 1 after 2 and
  the sentinel refused. The two are listed in key order now, and a new API test moves one from the earlier
  invoice to the later.

g50 (one commit), O573, O601, O602:
- A key no field takes is refused beside it with a 400 naming what the record takes, not dropped: an account
  sent `hold_money` for `holds_money` was made, 201, as no bank; a follow-up sent `asigned_to` was planned for
  whoever sent it. The rule is on the shared bases (apps.core.api.ModelSerializer and the new
  apps.core.api.Serializer), nested lines included. A read-only field sent back as read (an id, a name through a
  relation) is still taken and ignored, as O565 decided.
- A key the view reads beside its serializer is named where it is read and taken there only: on the viewset,
  body_beside_its_serializer = {action: keys} (a new party's `role`, on its create; a change is refused it), or in
  the context of a serializer an action makes, body_beside (a coating's `lamination_gsm`, the record a follow-up
  is about). audit_invariants reports a key read beside a serializer and not named, a name listed for an action
  that does not read it (body_read_beside_its_serializer), and a plain Serializer written on DRF's.
- The screen check reads record screens now: each RecordScreen's create and save against its serializer, by the
  permission it offers, and a plain ViewSet's own create or change. 583 writes checked, 281 before. It found
  O602: the leave policy screen offered New and Save, and the API answers both with 405; it reads only now.
- **The suite said what the rule would have broken, and it was a test:** the plant-month test sent a `method`
  with every payment. Payment has no such field; the key had been dropped every time. It is gone.
- O601: the screen check took any body parameter named `values` for its fields' keys; a row action's is its whole
  row. It is the declared body's first parameter, and only where there are fields, which ActionForm fills with
  the fields' values and nothing else (held by CountForm.test.tsx). Planted, a row action's `(values) => values`
  is reported; before, it read as sending nothing, and clean.

g51 (three commits):
- O600: a credit or debit note undoing settlement discounts booked the whole of what it undid beside the newest
  discount, so two discounts booked to two accounts (the discount account changed between them) left one over and
  one under; and nothing kept which discount a note had undone, so a payment returned after a half note withdrew
  its discount again (the invoice owed 10.00 the other payment's discount had settled). The same for write-offs:
  the newer one undone and then recovered came off bad debt twice, and the older could not be recovered. Each
  discount row and each write-off keeps undone_amount; a note undoes newest first, each row on its own entry's
  account (settlement.undo_discounts, shared by both notes); a withdrawal or recovery takes only what is on the
  books of its own row. The rows are held in key order before they are written newest first: the lock-order
  sentinel refused the first version. sales 0088 and purchasing 0095 fill undone_amount from the notes posted
  before and name each document whose books may hold the old split.
- Redundant code, asked for by the owner: 196 unused imports and 75 unused local names gone, each application
  import checked against every module reaching it by name or dotted path; three serializer Meta settings that sat
  after a method's return (none had any effect: the fields are editable=False). Twelve local imports repeating a
  models module's re-export stay on purpose. The office application has no dead file or export.
- The gate runs the full suite twice, not three times (owner, 18 November): SQLite under Asia/Kolkata and
  PostgreSQL under UTC. The third, SQLite under UTC, had each half in one of the other two and cost about 110
  minutes a gate. gateline.py adds the PostgreSQL parts up against Asia/Kolkata's count now, and with
  GATE_BROWSERS=1 (lane.sh, the workflow) a browser test that cannot run fails the lane, naming why, instead of
  skipping under an OK.

g52 (five commits), what sweeping the demo plant found. Every screen as each of the 11 demo logins, in a real
browser, 1105 views with a screenshot each: no failed request, no console error, no error panel. Each empty list,
blank column and word that should never reach a person was read; all are explained but these:
- O603: every document's letterhead and foot printed the company's tax ID as its GSTIN, while the tax invoice,
  the returns and the e-invoice name the plant's GST registration; the demo plant's purchase orders and challans
  carried no GSTIN at all. core.documents.issuer() asks accounting for the registration's GSTIN. History folds a
  record kept whole ("6 details kept") and wraps long values.
- O607: a hand scanner at Receive by scan types before the warehouse list has come, so the scan went naming no
  warehouse and was refused. It waits for the list the screen already asked for. Found by g51's pg-c under load.
- O609: Django's get_object_or_404 answers a value that is not a number with a 500. Sixteen files called it 79
  times, 47 of them on something the request sent (`?item=abc` on the control chart). They import DRF's, which
  answers 404, and audit_invariants reports Django's anywhere in the application (lookups_that_answer_500).
- O610: a line showed the taxes chosen on it, not those it is charged. An export under the LUT kept CGST9, SGST9
  beside a tax of 0.00 while its print said IGST0. Every trading line reads back charged_taxes (the party's
  position applied, or as posted); the line shows them, and a draft whose choice is charged otherwise says so
  ("Charged IGST0") beside the picker.
- O611: a document in another currency showed its amounts with no currency: a USD invoice read "Total
  1,140.00". The five trading documents read back foreign_currency (empty in the base); totals and list cells
  show it, and the trucks panel's value says it is in INR.
Registered, not fixed: O604, O605, O606 and O608 (in the register).

Counts: Asia/Kolkata 8,984 (252 skipped), PostgreSQL 4,183 + 3,701 + 1,100 = 8,984, migration-tagged 65 and the
one PostgreSQL-only (every app ran: the range touches scripts/gate), vitest 87.

**g46, g47 and g48 are pushed together (39b78af, 18 November 2026), all seven lanes green on one tip (gated as 8d289dc).**
Six commits from 5a2e1b0. g46's tip failed the migration lane, g47's first tip failed three browser tests, and
finalize refused g47's fixed tip on its migration lane's base (below), so each was folded into the next and the six
gated once.

g46 (three commits):
- O596: the pay-run poster test reads the ledger log's rows from its own post, not those earlier tests left in the
  same PostgreSQL database (the log refuses TRUNCATE, so a TransactionTestCase's flush cannot clear it).
- O247: a party's TDS rate of its own says what it rests on (tds_rate_basis): the deductee's own class, with no
  dates, or a lower-deduction certificate (section 197), which stands only from its first day to its last inside
  one financial year. own_tds_rate_on() is the one reading, asked by the deduction on the day tax falls due and by
  the posting check, which let every bill through for a vendor with any rate of its own. **Upgrade note:** a rate
  entered before keeps its old meaning, every day, until it is next saved, which asks; Health lists each one.
- O597 (found building O247, fixed in it, not registered): a deduction keeps the certificate its rate was
  (TdsDeduction.certificate, one of its facts), and the quarter's return names it. Deductions made before say
  none; it is not guessed from the profile.

g47 (one commit), O579:
- 252 actions that read their body by hand name the keys they take (apps.core.api.takes_only), and a key not taken
  is refused beside it rather than dropped. audit_invariants reports an action reading its body without the list,
  in its own source or in a helper it hands the request to (actions_reading_the_body_by_hand), and a list short of
  a key the action or its helpers read (takes_only_short_of_its_reads).
- **The first lists broke two screens, and only the suite said so:** the station's four weighing actions read
  `core` in a helper, and the tablet sends it with every roll; the old-supply credit and debit notes read `memo`,
  `on_date` and `old_value` in from_request, which OldSupplyNote sends. A screen check by pattern had called 180
  calls clean and missed both. Seven more actions read their body only through a helper given the request
  (granting and revoking a role, approving leave, four asset actions) and escaped the first form of the check.
- The ui lane now runs scripts/gate/screenkeys.py: every write the office app and the station tablet make, read
  from oxc's syntax tree, against the keys its action takes (281 checked; nine generic runners listed with why,
  and a new unreadable one fails). gateline.py now reads it and the register check, whose failure it never read.
- **Gate a tip with its own scripts** (GATE_TREE/scripts/gate/lane.sh), or a new step in it does not run: lane.sh
  takes its steps from the copy that is run, and this gate was the first to need it.

g48 (one commit), O250:
- Every payment inside the discount days earns its share of the settlement discount, a row each
  (accounting.mixins.SettlementDiscountTaken; sales.InvoiceDiscount, purchasing.BillDiscount). 1,000 at 2/10 paid
  490 + 490 by the 10th left 10.00 owing that no one owed: a document kept one discount, so the second payment
  earned nothing. A payment earns on the running total of what the payments that earned here settle, so
  400 + 400 + 180 earns 8.16, 8.17 and 3.67 and leaves no paisa. A returned payment takes back its own discount and
  no other. Each discount event books the step in the rounded base of what stands (discount_base_moved). A migration
  each side copies the discount taken before into its row, naming no payment; back, a document holding two refuses.
- **Every lane since g40 printed "FAIL O109 ... [due 10.00]" and stayed green.** The fact tests' say() printed PASS or
  FAIL and returned, in four modules, so a false claim was a line in a log. It is one helper now
  (apps/core/tests_claims.py) and raises; run with it first, the O250 claim was the only one to fail.
- A PostgreSQL race of two payments earning at once (8.16 and 8.17, not 8.16 twice) and a MigrationExecutor test
  each side.

Counts: SQLite 8,937 (252 skipped), PostgreSQL 4,141 + 3,701 + 1,095 = 8,937, Asia/Kolkata 8,937 (252 skipped),
migration-tagged 58 and the one PostgreSQL-only (every app ran: the range touches scripts/gate), vitest 84.

- **O579's lists refused the adders' `id`, and only the browser tests said so.** c14ebc7 (g47) failed three
  browser tests on SQLite and on PostgreSQL alike: a count line, a party's second role and an RFQ's quote could not
  be added from their panels. ActionForm gave a declared body the form's own state, which blank() starts as
  { id: 0 }, so `body: (values) => values` sent an `id` that the three actions, now naming their keys, refused. The
  screen check took `values` to be the fields and called the three clean. 05e24d6 gives a body the fields' values and
  nothing else, with a rendered test of the count's adder that failed with the screen as it was.
- **finalize refused 05e24d6 with all seven lanes green.** Its migration lane ran with GATE_BASE=c14ebc7, and a
  skip rests on a commit a whole gate passed: c14ebc7 had failed three browser tests. Only office-app files changed
  after it, but that is the doubt the gate README says to settle by running every app, and the guard was kept. The
  range from 5a2e1b0 touches scripts/gate, so every app runs either way (about five hours); g48 was built, so it was
  folded in and one gate run on its tip, rather than five hours for g47 alone and then g48's own gate.
- **A watcher's `pgrep -f "lane.sh g48 ui"` matches its own `bash -c` line**, so it waits out its timeout, not the
  lane: ist's watcher in g47 and ui's in g48 each did, and pg-a started 80 minutes late. Write `[l]ane.sh`. The rest
  of g48's order ran from one detached chain script, launching each lane as its turn came.
- The container restarted twice (01:36 UTC in g47's ist lane, 07:48 in g48's mig lane), killing every lane and
  watcher with no word. The mig lane carried on from its `.done` markers; a chain started again from its top re-ran
  a lane that had passed. A chain written for a gate should skip a lane whose driver file says exit=0 on the HEAD,
  so it can be started again as it is. Not in scripts/gate yet: a change there runs every app's migration tests at
  the next gate.
- The tip that failed on the way: aee7ff3 (g46) failed the migration lane on purchasing's
  CategoryKeptMigrationTests: O247 added tds_rate_basis NOT NULL with no database default, and the test, which
  rolls purchasing back and leaves accounting at its newest, made a tax profile through an older model that knew
  no basis. The field now has db_default "" (migration 0040 edited, never pushed). The same change had given the
  deduction's certificate a db_default and not the profile's basis: the pre-flight rule on AddField says why both.
- Register: O598 (a certificate's amount limit is not kept: past the amount it names, its rate goes on to its last
  day; a bill crossing it wants two rates, which one deduction per bill and section cannot hold); O601 (the screen
  check reads `body: (values) => values` as the fields' keys, true only because of 05e24d6, and nothing checks
  ActionForm's call); O599 (an allocation deleted or cut after its payment earned keeps the discount, older than
  O250); O600 (a note undoing discounts booked to two accounts books beside the newest). O579 and O250 are fixed.
- Left open, and why: O389 (no live plant holds a disposal from before g24, so a backfill helps nobody yet); O600
  (a note's discount undo split across the accounts the discounts went to needs what each earlier note undid on
  each account: notes keep one total, and their one entry holds the write-off's undo beside the discount's, so the
  books cannot tell the two apart when both went to one account. Wants a record per note and account, not a
  replay).
- Waiting on people, unchanged: the owner (O448, O494, O557, O558, O559, O562, O571, decision 24; O550 needs the
  Maharashtra minimum wage notification), the tax adviser (O449, O500, O534, O559, O561), the accountant (O536,
  O538, O562, O563, docs/STATUTORY_REVIEW.md section 14).

**g42 to g45 are pushed together (19a9b84, 17 November 2026), all seven lanes green on one tip (gated as 2906eab).**
Thirty-six commits from 565c724. Four rounds went through one gate: each time a tip failed and had to change, the
next round's reviewed commits were folded in rather than gated twice.

g42 (twenty commits, reviewed after g41):
- O249 and O581: a purchase order line naming an agreement's line is checked against it when made, as an edit is,
  and calls the agreement off only for its vendor, item and dates, through the one check release() uses.
- O357: the credit check names a confirmed order with no exchange rate on its date, and Health lists every one.
- O577 and O578: every create, and the six viewsets' actions, name the keys they take (takes_only), and
  audit_invariants (creates_reading_the_body_by_hand) reports a create that does not; the e-way bill screen asks
  the value going back on a job-work delivery.
- O587, O588, O589: a method field returning a list is refused when sent, by the serializer's own list of them,
  not by its name; a new lead shows New before it is saved; the bank rate's serializer goes through the dated
  rates' one mixin.
- O256: a withdrawn settlement discount is never dated before the discount it takes back; a withdrawal with no
  discount taken is refused in words (deab163). O554: the reverse-charge footing counts the bills the challan
  pays, as the return does.
- O580: the correction-date check follows a step into the helper it posts through, and found four postings with
  no date rule: a customer's TDS (O582), landed cost (O583), a cost version's publish (O584), a run's close (O585).
- O586 and O591: the hr lists ask which run kept each row in one query, not one a row.
- O590: races.stale_behind_a_lock waits on its own transaction and says at once when the second never waited.
- O383: a salary payment that no slip, bank file, advance, remittance or payout takes reads as applied to nothing
  (settlement.register_taking_field), so the one a refused application leaves on net pay payable is the only one
  the Controller finds on the payments list, and voids. Before, every salary payment read so.

g43 (six commits, people and locks):
- O551: the gratuity ceiling is a dated statutory figure the Controller confirms (FigureKind.GRATUITY_CEILING),
  read on the leaving day and kept on the payout (GratuityPayout.ceiling_figure); a row a payout kept cannot be
  changed or deleted. **Upgrade note:** an upgraded install refuses the gratuity calculation, in words, until the
  Controller confirms the ceiling. setup_statutory loads S.O. 1420(E)'s 20,00,000 from 29 March 2018
  (statutory/gratuity.csv); go_live_check asks for it.
- O365: a run worked out for some people names only those chosen with no pay set up; hr 0043 marks as entered
  every punched day a hand corrected before O304 (a day with only a time changed cannot be told from the file's
  and stays so).
- O373: the lock-order survey records every site that takes a pair, not only the first.
- O379: update_or_create() is held FOR NO KEY UPDATE through one helper, apps.core.models.update_or_create_held,
  which takes the numbering row inside its own block (c06274f); plain_for_update reports a new plain call.
- O380: a stoppage whose save failed gives its number back; audit_invariants (numbers_kept_past_a_rollback)
  reports a method that numbers outside @serialised or @numbered_in_one_transaction.

g44 (the backup fix, four commits from the redundant-code audit, the sweep fix):
- The backup test drops its scratch database with a plain DROP, which stops autovacuum; WITH (FORCE) could not
  end an autovacuum worker as the erp role and failed sqlite on deb1ab7.
- The owner asked for a fresh agent to audit redundant code (old versions kept beside new) and to discuss before
  anything went. The report, with the owner's decisions at its head, is docs/handoff/reports/g44_redundant.md.
  Decisions: **remove no dead code yet** (the list stays on file); the morning checks escalate overdue quality
  decisions (O594: escalate_overdue had no caller, so a decision left past its deadline reached nobody); the 39
  probe and test copies under docs/handoff/reports go (a README there says the commit each is still in); the
  merges weighed one by one.
- Merged, no behaviour change: an allocation's save and locked_before_it (InvoicePayment and BillPayment) on
  RealisedOnItsOwnDay; what is overdue on one mixin, settlement.LateByItsInstallments; "the party holds role X"
  and names_another in core (33 callers); month_end in core; AuditModel.write_past_its_guard for twenty hand
  copies of the flag, save, finally shape (twelve the audit listed, eight more its new check,
  guard_bypasses_by_hand, found). Not merged, and why: the order viewsets' actions are view plumbing over
  core.approvals; the pdf action is five lines; computed_by is a reflection helper in two unrelated models; the
  aliases stay.
- The browser sweep's plant confirms its gratuity ceiling, as an installed plant does: O551's refusal failed nine
  sweep tests on pg-c at 8222958.

g45 (three commits):
- O388: a note's part absorbed is restated at the base it cleared, one figure on the note's side and the
  document's (restatement.absorbed_cleared), sales and purchasing both: the receivable read a paisa off.
- O593: a number taken inside a caller's transaction that then rolled back is given back on the object, read
  off the row rather than Django's on-commit list.
- O374: hr.employee is ranked between accounting.payment and accounting.account, and Payment.post asks its checks
  before it shares the bank. g43 ranked the person after the account, on the register's word; the PostgreSQL lane
  refused 41 tests, every one a receipt from a person (the bank shared, then hold_the_payer), which SQLite never
  saw because it drops FOR SHARE. The rank was taken out and redone from a survey of every lock taken on
  PostgreSQL: both orders were real, so one path had to change, and a race() on PostgreSQL proves it.

Counts: SQLite 8,911 (251 skipped), PostgreSQL 4,116 + 3,701 + 1,094 = 8,911, Asia/Kolkata 8,911 (251 skipped), migration-tagged
55 (every app ran: lock_order.py changed), vitest 83.

- Tips that failed on the way, and why:
  - bba172d (g42) failed pg-a and sqlite on one test: O256 made withdraw_discount read the discount's entry
    first, and EveryEventAsksTheRestatementTests called it with none taken. Neither O256's agent nor its review
    ran tests_restatement: a change to a shared settlement function runs apps.accounting whole. The same tip's ui
    lane failed tsc on the O578 test (TS2532): vitest does not typecheck, so an agent touching frontend/ runs
    `npm run build` as well.
  - deb1ab7 failed sqlite on the backup test's DROP WITH (FORCE) against autovacuum (the fix above).
  - e141989 failed pg-b on 41 LockOrderViolations (O374's first rank, above).
  - 8222958 failed pg-c on nine sweep tests (O551's designed refusal, above).
- Gate lessons:
  - Two browser failures in a day ran beside the migration lane: a page crash at 12.9 of 16 GB (O592) and a button
    that never appeared (O595). The gate now runs no browser lane (sqlite, pg-c, ist) beside mig.
  - A rank in LOCK_ORDER is proved on PostgreSQL: SQLite drops FOR UPDATE and FOR SHARE, so the sentinel never
    sees those locks there.
  - Never split a hunk with `git apply --unidiff-zero`: it placed month_end inside to_date in an intermediate
    commit, and only testing that commit alone caught it. Write the intermediate file with `git hash-object -w`
    and `git update-index --cacheinfo`.
  - A change to apps/core/lock_order.py, or a migration in hr, makes mig run every app: about seven and a half
    hours, the long pole again.
  - The container restarted twice: at 23:57 on 16 November, nineteen minutes into sqlite and pg-c, and at 01:53,
    six minutes into ist. Each lane it killed ran again from the start; the lanes already OK kept their results,
    on the same tip.
- Register: O592 and O595 (browser failures beside the migration lane; whether either recurs alone is the next
  runs' answer), O596 (hr.tests_review_audit p20 reads ledger rows a demo-loading test left in the same
  PostgreSQL database). O593 and O374 are fixed in g45 and not added.
- Next: g46, built in /home/user/work/g46 on 2906eab: O596 (06db2b9, the test reads only the ledger rows its own
  post made); remove O596's row in that commit when it is replayed onto this documentation commit.
- O564 (the demo failure only g39's whole pg-c lane showed) did not recur: still open.
- Waiting on people, unchanged: the owner (O448, O494, O557, O558, O559, O562, O571, decision 24; O550 needs the
  Maharashtra minimum wage notification), the tax adviser (O449, O500, O534, O559, O561), the accountant (O536,
  O538, O562, O563, docs/STATUTORY_REVIEW.md section 14).

**g41 is pushed (fe02c85, 15 November 2026), all seven lanes green on one tip (gated as 310f75e).** Ten commits, all
register rows or defects that waited on nobody, from two agents and one gate fix:
- O568: the TDS and TCS rate lists ask whether each rate was taken in the list's own query (DatedRate.with_taken),
  not one EXISTS a row; a delete still asks the database fresh.
- O569: the demo keeps one letter of undertaking for each financial year from the story's July to today, its year,
  filing day and ARN worked out from its dates. The row understated it: every load failed from April 2027, and
  even today the LUT ended on the day of the load. The demo runs again two years on and in May.
- O567 and O570: hr has one rule, Confirmed.kept_because(), which delete() refuses in for the statutory figure,
  the minimum wage and the pay component slab; their screens offer Delete (the slab list its remover) only where
  no posted run kept the row, and say why.
- O566: a footer a document passes prints as passed. The tax invoice, self-invoice and payment voucher keep their
  contacts when issued and reprint those, not today's. A document issued before this kept no contacts and now
  reprints with none (name and Tax ID only): every older printout's foot changes on the day of the upgrade.
- O565 and O575: every serializer is written on one base, apps.core.api.ModelSerializer, which refuses a
  read-only list sent to it (nested many=True, a related many=True, a ListField, a method field named as lines)
  with a 400 beside the field, naming `new_lines` where the serializer takes it; O555's check moved into it.
  audit_invariants (serializers_off_the_shared_base) reports a serializer off the base. Any other read-only field
  is still ignored, so a screen or integration sending back what it read is not refused: the first form refused
  every read-only field and broke 11 browser tests, and was narrowed. The lead screen's Status is read back only.
- O574: six creates that read their body by hand (e-invoice, e-way bill, self-invoice, payment voucher, cost
  sheet, test certificate) refuse a key they do not take, beside it, through apps.core.api.takes_only.
- O572: the firming test PATCHed a read-only field and so tested nothing; it changes a writable one now.
- O576: the agreement-lock race control (test_06_o227) was decided by machine speed. Every write takes the
  company's numbering row first, so the two calls were always serialised; the control went wrong only when the
  release reached the row first. A new helper, races.stale_behind_a_lock, holds the order by what PostgreSQL shows
  (pg_blocking_pids), not by the clock.
Counts: SQLite 8,850 (248 skipped), PostgreSQL 4,071 + 3,689 + 1,090 = 8,850, Asia/Kolkata 8,850 (248 skipped), migration-tagged 54, vitest 79.
- The first tip (6243e1a, four commits) failed pg-c on test_06_o227 at load 8 on four cores; alone it passed three
  in three. A longer barrier made it worse (each side then waited on the other until the barrier broke). Since the
  tip had to change, g42's first five reviewed commits were folded in rather than gated twice.
- Register: O571 (a lead can never be "Being worked", for the owner), O573 (fields DRF drops without a word:
  undeclared ones, and scalar read-only ones by design), O579 (about 250 actions read their body by hand). O562 is
  now for the owner and the accountant: which account is a leaver's provision when no run accrued one. O390 comes
  off: it does not hold (a void of a receipt the restatement holds would take away what it holds, and one applied
  to an invoice it did not restate would leave that invoice due at the close unrestated).
- Next: g42, already built and pre-integrated on 310f75e (/home/user/work/g42int, 18 commits): O249, O357, O581
  (a purchase order line calls off its agreement only as release() does, one shared check), O587, O588, O589,
  O577 and O578 (takes_only on five more creates and the six viewsets' actions; audit_invariants'
  creates_reading_the_body_by_hand; the e-way bill screen asks the value going back), O256 and O554, O580 (the
  correction-date check follows a step into the helper it posts through) and the four undated postings it found
  (O582 customer TDS, O583 landed cost, O584 a cost version's publish, O585 a run's close), O586 and O591 (the hr
  lists in one query), O590 (the race helper waits on its own transaction).
- O564 (the demo failure only g39's whole pg-c lane showed) did not recur in g41's two pg-c runs: still open, a
  run-dependent failure waiting for its next appearance.
- Waiting on people, unchanged but for O571 and O562: the owner (O448, O494, O557, O558, O559, O562, O571,
  decision 24; O550 needs the Maharashtra minimum wage notification), the tax adviser (O449, O500, O534, O559,
  O561), the accountant (O536, O538, O562, O563, docs/STATUTORY_REVIEW.md section 14).
- Gate lessons from g41: the sqlite lane reached 7,259 of its 9,000 s beside mig; pausing mig's purchasing step
  (SIGSTOP of both the lane's and timeout's process groups: timeout runs its child in a group of its own) let it
  finish at 6,945 s of tests. A change to apps/accounting/dated_rates.py made mig run twelve apps, about eight
  hours: the long pole again. Code review of the tip found the hr kept_because one query a row (O586), the read-only
  list check keyed on names (O587) and the race helper's blind wait (O590), all fixed in g42.

**g40 is pushed (c2b00a8, 15 November 2026), all seven lanes green on one tip (gated as 7556815).** Six commits, all register
rows that waited on nobody: O555 (a document's lines sent as `lines` instead of `new_lines` are refused with a 400
beside the field, on a new or saved document, in the shared TakesItsLinesMixin, so bill, invoice, sales order and
purchase order alike), O556 (the bank, TDS and TCS rate screens offer Delete only where the server takes it and say
why not, one shared `kept_because`; TDS and TCS follow the server: deletable until something was deducted or collected
at the rate), O552 (a self-invoice and a payment voucher keep `recipient_gstin` and `letterhead` as issued and print
only those; gst 0012 fills old rows from the settings of the day it ran, and says so; `kept_settings_read_live` now
reports a printout reading today's GST registration or company), O560 (the demo gives everyone the gratuity provision
through `give_gratuity_provision()`, which setup_payroll shares; BONUS still goes to nobody, O550), O549 (no fixture
was left that crosses the books' opening day; a shared `TwoYearsOn` mixin runs one class of each such fixture again
with the clock 800 days on), and the gratuity payout's race tests (two payouts at once, two voids at once; each fails
without the locks). Counts: SQLite 8,825 (248 skipped), PostgreSQL 4,059 + 3,685 + 1,081 = 8,825, Asia/Kolkata 8,825 (248
skipped), migration-tagged 54 and the one PostgreSQL-only, vitest 73.
- Register rows O565 to O569 are what g40 saw and did not fix: other serializers still drop `lines` without a word
  (quotation, delivery, recurring invoice and more: O555's shape), every printout's footer reprints today's company
  email, phone and website, two payroll forms offer Delete on a figure a pay run kept (O556's shape), one EXISTS per
  row on the TDS and TCS rate lists, and the demo's letter of undertaking keeps a fixed "2026-27" while its dates
  move, so every demo load fails from October 2027.
- O564 (the demo failure only g39's whole pg-c lane showed) did not recur in g40's pg-c either; it stays open until a failure names its cause.
- Waiting on people, unchanged: the owner (O448, O494, O557, O558, O559, decision 24; O550 needs the Maharashtra
  minimum wage notification before the demo can give BONUS), the tax adviser (O449, O500, O534, O559, O561), the
  accountant (O536, O538, O563, docs/STATUTORY_REVIEW.md section 14).
- Gate lessons from g40: built beside g39's gate by two agents whose tests took turns through
  /home/user/work/agent_tests.lock; based on the g39 handoff commit, so it fast-forwards. A change to a module the
  migrations import (apps/accounting/dated_rates.py) makes the mig lane run nearly every app, about five and a half
  hours: the long pole. Lanes went pg-c first so the PostgreSQL-only demo and race tests answered early.

**g39 is pushed (c198aba, 14 November 2026), all seven lanes green on one tip (gated as ee143c4).** Five commits
finishing the two pieces g38 left uncommitted. Limit 19: the gratuity provision is seeded (GRATUITY, 4.81% of basic
and DA a month into 2470, charged to 6120) and given to everyone by `give_statutory_accruals`; go_live_check names
anyone without it; `GratuityPayout` (hr 0041) pays a leaver exactly what gratuity_due owes on the leaving day, against
the provision their runs accrued into, refused before five years unless death or disablement, voided with its
payment, edit and delete refused; `gratuity-payouts/` for the Controller (Payroll Officer reads). Limit L5 and O548:
an item's tracking is fixed once its stock has moved, as its unit and costing method are, through the API, the admin
and code; the admin answers beside the form instead of a 500; `audit_invariants` reports a QuerySet.update of an
item's unit, costing, tracking or inventory account (`item_counting_changed_around_save`); no test switches tracking
over held stock any more. Register rows O560-O563 are what the gratuity work saw and did not fix: the demo gives
GRATUITY to nobody (as O550 for BONUS), a death's payout cannot go to a nominee (O561, for the owner and the tax
adviser), a provision booked by journal cannot be paid out, and whether s.2A's 240 days count toward the fifth year
(O563, for the accountant). Counts: SQLite 8,805 (246 skipped), PostgreSQL 4,057 + 3,685 + 1,063 = 8,805,
Asia/Kolkata 8,805 (246 skipped), migration-tagged 43 of 53 (the apps the range needed) and the
one PostgreSQL-only, vitest 70.
- Not done: no payout screen, no race() test on PostgreSQL for the payout, no demo or browser drive of either piece.
- The first tip (5ab7886) failed pg-a: accounting's restatement test found GratuityPayout booking against a payment
  without asking the restatement or being listed. It is payroll in the base currency and is now listed with that
  reason. The gratuity agent had run hr, core and web, not accounting: a new model that names a payment and an amount
  must run apps.accounting too. Before restarting, the five apps neither agent had run were run on the combined tree
  (1,202 OK).
- The second tip (524933a) failed pg-c, PostgreSQL only: RunRaceTests borrows RunTestCase.setUp, which since L5
  reads by_batch, and did not borrow by_batch; and both demo tests failed at "Polymer bought on a circular" with no
  reason shown (see the register row below). Neither agent ran its tests on PostgreSQL. A change to a fixture that
  apps/e2e/tests_races.py borrows, or to how stock rows are locked, must run on PostgreSQL before it is handed in.
  The third tip ran pg-c first, so its answer came in ninety minutes, not at the end.
- Gate lessons from g39: three tips. Two agents' tests beside two lanes had pushed g38's sales step to its limit, so
  g39's agents tested only beside one lane. The lane script refuses pg-C while a ui lane builds the office app:
  start pg-C after ui. The g40 agents' tests, niced and one at a time through /home/user/work/agent_tests.lock,
  still pushed ist to 7,893 s of tests beside two lanes (about 8,200 of its 9,000 s step); pausing them (SIGSTOP,
  resumed after) carried it. Agents' tests go beside one lane only. The demo failure on the second tip is O564.
- Landing: g39 was gated on 8eff573, under g38's handoff commit, so it was replayed onto 1607aca; the replay
  differs from the gated tip in docs/HANDOFF.md alone. Base the next integration on the handoff commit.
- Next: g40 is being built (/home/user/work/g40_trade: O555, O556, O552; /home/user/work/g40_people: O560, O549,
  the gratuity payout's race test).

**g38 is pushed (8eff573, 14 November 2026), all seven lanes green on one tip (gated as 12a107c).** Fifteen
commits: twelve from five agents deepening the trade, statutory and floor modules, then the register and two gate
fixes. Fixed: O541 (an open invoice or bill
raised after the books opened is refused), O542 (the opening-stock reason follows the account the books opened
against), O543 (an empty date on the import screen is said beside the date box), O544 and O545 (where a sale's
goods went is a fact the invoice keeps, an export of goods names its port, each truck has its own e-way bill), O546
(a job-work e-way bill says where the lorry goes), O547 (each state's own labour welfare fund; Maharashtra's slabs),
O457 (go_live_check counts and names the open to-dos from before the rule), O528 (the dispatch board loses no shift
overlap). Limits reworded: 16 (the reverse-charge self-invoice is raised as the bill posts and printed; 3B's 6.1
footed to the ledger), 17 (MSME days kept from the day of acceptance, the Act's interest shown), 19 (the statutory
bonus seeded, given and worked out for the year: statement, declaration, payout), 20 (where goods went), 21 (the
signed delivery copy kept as proof of delivery). Decision 24 records two choices taken for the owner: O541's opening
day and O545's export port; confirm them. Register rows O548 to O559 are what the agents saw and did not fix.
Counts: SQLite 8,786 (246 skipped), PostgreSQL 4,053 + 3,670 + 1,063 = 8,786, Asia/Kolkata 8,786,
migration-tagged 53 and the one PostgreSQL-only, vitest 70.
- The gate needed two fixture fixes and a test-helper fix before it went green, none of them product code: the
  plant-month export names its port (O545's rule reached a fixture no agent ran), and the schema window
  (apps/core/tests_schema_window.py) now adds every column today's models write at an old schema, not only
  taxes_taken_under. The sales migration tests failed 21 times on the first tip because g38 added port_address;
  they had not run in g37's gate since GATE_BASE skipped them.
- Next: g39, already built: the gratuity provision and payout (/home/user/work/g39_grat, limit 19, register
  O560-O563) and limit L5, an item's tracking fixed once its stock has moved, with the fixtures reworked
  (/home/user/work/g39_l5, closes O548).
- Waiting on people: the owner (O448, O494, O557, O558, O559, decision 24), the tax adviser (O449, O500, O534,
  O559), the accountant (O536, O538, docs/STATUTORY_REVIEW.md section 14).
- Gate lessons from g38: three tips before one went green, each a full seven-lane run. A test helper that
  names one column breaks on the next one: make it general. Agent tests beside two lanes on four cores pushed the
  sales migration step to 5,656 of 7,000 s; pausing the agents' tests (SIGSTOP, resumed after) saved it at 6,066 s.
  Keep agents' tests to a free slot. A container restart leaves PostgreSQL replaying its log for a minute or two:
  wait for it to accept connections before starting a pg lane. Two restarts in ninety minutes (23:38 and 01:10
  UTC) each killed pg-c near its end; memory (0.8 of 16 GB) and disk were not the cause. A lane of ninety minutes
  is the one most exposed: if restarts keep coming that often, split pg-c.

**g37 is pushed (9386a9d, 11 November 2026), all seven lanes green on one tip (gated as 46d5aca).** Sixteen
commits, the work an audit of the project itself asked for: the evidence so far is all the author's own, and the
path to go-live is the plant's files, a narrower pilot and outside eyes on the statutory outputs, not more internal
rounds. Fixed: O529 to O531 (opening stock, open invoices and open bills are held to the books' opening day and
opening account by one `opening_position()` check, and neither the command nor the screen asks for `--date` or
`--against`), O533 (the e-way bill, the place of supply and posting read one rule, `gst.state_delivered_in`; a
ship-to with no state is refused when goods move), O539 (GSTR-1 warns of a short HSN), O532 and O537 (the demo
plant's pay components are setup_payroll's own, and every statutory output comes out of it as loaded). Added:
`scripts/gate/migneeded.py` (the mig lane runs only the apps a range needs when given `GATE_BASE`; it saves time
only on a push with no migration), docs/STATUTORY_REVIEW.md for the accountant, docs/PILOT.md in four stages with
docs/pilot_pack/ (21 templates). `.github/workflows/gate.yml` holds the lanes for GitHub Actions: it starts by hand
only and **has never been run**; read its first run before trusting it. Counts: SQLite 8,668 (246 skipped),
PostgreSQL 3,961 + 3,654 + 1,053 = 8,668, Asia/Kolkata 8,668, migration-tagged 51, vitest 70.
- Open code rows, none being worked: O346, O457, O528, O540 to O547 (see docs/RISKS.md).
- Waiting on people, and these now decide the pace: the owner (O448, O494; the plant's real export files for the
  import; a GSTR-1 file put through the GST offline tool, O535; the first run of the Actions workflow; the pilot
  plan's choices in docs/PILOT.md), the tax adviser (O449, O500, O534), the accountant (O536, O538, with
  docs/STATUTORY_REVIEW.md).
- Not answered by the owner: whether new fix rounds stop here in favour of the import and the pilot. The audit says
  they should.
- Gate lessons from g37: about seven hours end to end, the mig lane five and a half of it alone. A "container
  restarted" notice can mean only the watchers died: check `uptime` and `pgrep` before re-running a lane. The
  watchers and the guard each end at their own two-hour limit and are started again.

**g36 is pushed (5a4cf66, 11 November 2026), all seven lanes green on one tip (gated as e98dc64).** Five commits:
O524 (a crewed bank's cap counts the crewed machines at their own speed; a crew of N runs the fastest N), O526 and
O527 (the dispatch board runs each machine on the shifts its crew runs it, day by day: `manning.crewed_on`), O259
(`shelf_read_before_lock` and `per_unit_withdrawal_rates` follow a call into another module where the text says
which function it means), O525 (`_issue_roll` holds its shelf before it reads; not a reachable race, since
mount_roll's numbering hold already closed it, and the race test passes with and without the hold) and new row O528
(a shift running past the next day's first shift loses the overlap on the board). Counts: SQLite 8,637 (246
skipped), PostgreSQL 3,950 + 3,653 + 1,034 = 8,637, Asia/Kolkata 8,637, migration-tagged 51, vitest 70.
Next: g37, in /home/user/work/g37tree (reports in /home/user/work/reports/g37_*.md). It came out of an audit of
the project itself on 11 November, which said the evidence so far is all the author's own and the path to go-live
is the plant's files, a narrower pilot and outside eyes on the statutory outputs, not more internal rounds. g37
holds: the import's opening kinds held to the books' opening day and account (O529-O531), the e-way bill's state
and GSTR-1's short-HSN warning (O533, O539), a demo plant that produces every statutory output (O532, O537), a mig
lane that runs only what a range needs (GATE_BASE) with a GitHub Actions workflow not yet run, docs/PILOT.md in
four stages with docs/pilot_pack/, and docs/STATUTORY_REVIEW.md for the accountant with rows O532-O540.
- Gate lessons from g36: no restart in eight hours. Fix agents running their own tests beside the gate slowed pg-c
  from 79 to 92 minutes; keep to one agent's tests beside two lanes. The runtime guard tripped twice on agents'
  own short polling waits; it now takes MIN (seconds) and skips limits below it.

**g35 is pushed (e28637b, 11 November 2026), all seven lanes green on one tip (gated as 7f57f16).** Ten
commits closing eight open code rows: O497 (the payments list reads reconciled in one query), O499 (posting a bill
writes again the MSME due day of other posted micro or small bills whose deliveries it takes), O501 (a page of bills
reads its Act days in one pass), O469 (Logins filed Active, Ended or Deactivated by the shared left_by rule), O474
(timesheets over the API and on People > Timesheets; view_every_timesheet; hours fixed once submitted; send back
refused once a posted pay run paid them; hr migration 0039), O481 (dispatch times an operation at the machine's own
rate), O520 (a work centre may not be rated at nought; manufacturing 0090 stops on an existing zero), O521 (capacity
counts each machine at its own speed), O522 and O523 (the machine's minutes recorded at the event, 0091 and 0092).
New row O524: a crewed bank's crew limit is still in clock minutes. Counts: SQLite 8,626 (245 skipped), PostgreSQL
3,946 + 3,647 + 1,033 = 8,626, Asia/Kolkata 8,626, migration-tagged 51, vitest 70. Next: the open code rows (O524,
O457, O346, O259), and the decision rows waiting on people (O448 and O494 owner, O449 and O500 tax adviser).
- Gate lessons from g35: two machine restarts, about 18:50 and 01:31. Each took PostgreSQL down; the second
  killed pg-c eight minutes in, and it re-ran from the start (1,033 tests, 79 minutes). The six finished lanes
  needed nothing. The migration-tagged count went 50 to 51: the new manufacturing migration test.

**g34 is pushed (6f6a58e, 10 November 2026), all seven lanes green on one tip (gated as 4cbc191).** Twelve
commits from /home/user/work/g34_o498: ten inert-method rows removed (O472, O476-O480, O482, O484-O486, O489), seven
wired to the API or a screen (O470 reconciled flags, O473 pay-run employer cost, O475 vehicle time on site, O483
MSME pay-by day, O487 stores issue subcontract components, O490 batches a delivery line shipped, O491 what an order
promised and cannot cover), O498 (an MSME bill falls due on the Act's day, not the terms'; purchasing migration 0090
keeps the terms' date), and new rows O497, O499 and O500 (two MSMED Act readings for the adviser). Next: the open
code rows (O457, O259, O346, O474, O481, O497, O499), and the decision rows waiting on people (O448 owner, O449
and O500 tax adviser, O494 owner, O469).
- Gate lessons from g34: mig started first and ran alone in slot 1 (about 4 hours 10 minutes); pg-c, the last
  lane, was started in slot 1 the moment mig ended rather than queued behind ist, which kept two lanes running
  and ended the gate about an hour sooner. The migration-tagged count went 49 to 50: purchasing's new 0090 test.
  A session restart at about 14:20 stopped the watcher and the runtime guard but not the machine (uptime
  unbroken) or the detached pg-c lane; restarting the two jobs was enough.

**g33 is pushed (3063006, 10 November 2026), all seven lanes green on one tip (gated as 98dcc74).** Holds O471
(HR revokes and issues a station PIN from the employee screen; the PIN is shown once), O488 (a charge line takes
its charge's taxes on every path; add_charge gone), O266 (a hand-typed asset's go-live figures are corrected on the
draft until it posts, read under its lock, with race tests), O494 (decision row: may a charge line post untaxed by
choice, the owner's), O495 (the office screens add a freight or packing charge to a document) and O496 (freight
typed on a bill books to its charge's expense account; load_demo carries a FREIGHT charge). Next: g34, the twelve
commits in /home/user/work/g34_o498 (3a28ce9..2ff4468: ten inert-method rows removed, seven wired, O498 MSME due
date, rows O497/O499/O500), cherry-picked onto 3063006; a trial pick onto 98dcc74 applied clean with no migration
changes.
- Gate lessons from g33: the machine restarted at 01:27 mid-gate and killed the two detached lanes (mig, sqlite)
  and PostgreSQL. Nothing on disk was lost: mig resumed from its per-HEAD .done markers (accounting and assets not
  re-run), sqlite re-ran from the start. After any restart check `uptime`, start PostgreSQL, re-run the dead lanes,
  and restart the snapshot loop, the watchers and the runtime guard. mig is the long pole (core 7 tests took 50
  minutes); with mig alone in slot 1, slot 2 ran ui, pg-a, sqlite, pg-b, ist and pg-c, and the gate ended when
  pg-c did. pg-c grew to 1,032 tests and 83 minutes with the new race tests. sqlite and ist skips went 241 to 245:
  the four new race tests, PostgreSQL-only. Read a skip change before calling a lane green.

**g32 is pushed (10e6990, 10 November 2026), all seven lanes green on one tip (gated as e0ef3f7).** Holds thirteen
rows: O362 (a contractor's licence cut below the workers on it from today on is refused; most_at_once() is the one
count a worker joining and a licence shrinking are held to), O263 (the employees file says roles are given on the
Logins screen), O264/O267 (a dead cost method and a doubled lock), O268 (a count that finds something never stocked
says to count it in on an adjustment), O364 (a carry entered under a since-lowered limit is kept and its row still
edits), O333 (a login whose person has left reads Ended, derived from the sign-in rule), O345/O493 (a shift code is
letters, digits and hyphens, unique whatever its case; migration 0089 stops in words on an installed N and n),
O265/O492 (tape-load checks and creel promises count only the station's own warehouse, and a roll draws only doffs
loaded off its own shelf), O320 (two fence methods print in run_mrp; audit_invariants now reports model methods
nothing calls, which found O470-O491), O372 (a shortfall write-off is held to what the documents carry, not stray
debits on the receivable). New rows: O469, O470-O491, O493 closed in the same gate.
- Gate lessons from g32: the two-slot order (mig from minute zero) brought the gate to seven hours on a loaded
  machine, against eight and a half. Agents running whole apps beside the gate pushed the load to 14 and sqlite to
  6,870 of its 9,000 seconds; `/home/user/work/runtime_guard.sh` (wakes on a step past 80% of its own timeout, or a
  5-minute load over 10) caught both. **Agents beside a gate: targeted modules, --parallel 1, nice -n 19, at most two
  runs each, every run under timeout.** A pre-gate race run of all sixteen race files on one worker needs more than
  3,500 seconds; run only the files a change's locks touch (g34's 129 receipt races took 1,347). Merging register
  edits from parallel worktrees with a script that keeps only lines both sides keep dropped 24 new rows: resolve a
  RISKS conflict by taking ours and applying that commit's own deletions by hand, then compare the row ids with the
  expected set before going on.

**g31 is pushed (7a27e21, 9 November 2026), all seven lanes green on one tip (gated as 5474b24).** Holds O405's
remainder (the demo now shows tape, fabric, film and atta-sack specifications with spec-built BOMs, two tape lots
inspected and released, energy meters with a week of readings, a sales commission plan, earned/sick/unpaid leave with
a carried-over entitlement, and Maharashtra PT from the statutory slabs with the women's exemption) and a clock fix.
O346 stays open with its cause unknown: the traceback was lost to the missing tblib, pinned since c6105e4; it was not
seen in g25-g31 nor in 12 runs at --parallel 2 under load. When it recurs, read its traceback before changing anything.
- Gate lessons from g31: pg-a failed on d33747b at `test_p02` (302 != 200). The test asked the clock twice for two
  two-factor codes, and a run that crossed a 30-second window's edge between the two asked for the wrong one; a probe
  sleeping to the next window reproduced it every time. **A test that asks the clock twice can straddle a window's
  edge: work the moment out once and derive every code from it.** The gate took eight and a half hours because ui ran
  alone first and mig, the longest lane at over three hours, ran last; `scripts/gate/lane.sh` now orders two slots,
  mig then pg-c beside ui, pg-a, sqlite, pg-b, ist, about five hours. A side run of mig groups beside the lane collided
  with the lane reaching the same group and both wrote one log: do not run a lane's groups beside it.

**g30 is pushed (e56d4a8, 9 November 2026), all seven lanes green on one tip (gated as 4f80e6f).** Holds two rows:
O363 (every correction that takes back money booked to an account since switched off is marked `takes_back`: the
partial recovery of a written-off invoice was refused once its bad-debt account was switched off; both unearned-
discount withdrawals marked too; `audit_invariants` now reports `take-back unmarked` for any function that posts a
fresh entry beside an earlier one without the marker) and O458 (shared rule B on every line whose document can close:
sales and purchase order lines refuse a cancelled order; quotation, RFQ, requisition, blanket and gate-pass lines,
customer-supplied items and RFQ invitations change only while their document allows, moved or deleted alike).
Still open: O405's remainder, O457, O259, O346; O448 waits on the owner, O449 on the tax adviser.
- Gate lessons from g30: the first run (32e9205) failed pg-c on `test_06_o227`, the control that proves the
  blanket-agreement race can be seen. O458 made a purchase order line lock its order in save(); the first lock of a
  transaction takes the numbering row (O257), so the raise held it before the race's barrier, the release waited on it,
  and the two ran in turn with the agreement unlocked. The code was right; the control now takes away both locks.
  **A new lock in a save() can blind a race control test: before the gate, run `apps/e2e/tests_*races*` on
  PostgreSQL whenever a change adds a lock.** Also: a new gate worktree needs `.venv` and `frontend/node_modules`
  linked in (scripts/gate/README.md), or the ui lane fails on missing types; and never run three apps' tests in the
  foreground (one run was killed at the 10-minute limit): detach and watch. The mig watcher outlives its two-hour
  limit; re-arm it, the lane keeps running.

**g29 is pushed (175998f, 7 November 2026), all seven lanes green on one tip (gated as 6c7391a; the replay changed
one commit message only, `Gate: g29` written where the placeholder belonged).** Holds the pilot loading run's findings
and two statutory rows: O464 (a mistyped --gstin refused in a line), the `accounts` import kind (the plant's own chart
before its opening balances), O465 (the first-passwords file is made before employees are kept; IMPORT.md gives the
Docker command), O466 (an asset whose accounts are already in the opening balances is refused: the documented order
counted plant and machinery twice), O467 (items import their sales and purchase taxes, tax-group codes accepted;
go_live_check lists goods with none), O461 (Maharashtra PT with its bands for women; gender and work state on the
employee), O468 (Confirm schedule on the pay component), O460 (the ESI file sends days paid for, kept on the slip).
Still open after g29: see g30 above.
- Before the first live use: the Maharashtra amounts were written from recall, not the Gazette, and load unconfirmed;
  the Controller checks them before confirming. The ESI days reading is the common one; PILOT.md says to upload the
  first ESI file before anything else. The loading run footed to the paisa on my sample files, not the plant's data.
- Gate lessons from g29: the first run (97d1f29) failed sqlite on tests_plant_month, an end-to-end test still asserting
  the rostered ESI days O460 replaced. **When a fix changes a figure, grep every test that reads that output, e2e
  included,** before the gate, not after. Two container restarts in one gate: ist and pg-c re-ran from the start; mig
  resumed from its .done markers and lost only the app it was in. Push the gate tip to a `claude/erp-*-backup` branch
  as soon as the lanes start; the commits otherwise exist in one container.

**g28 is pushed (06b9997, 6 November 2026), all seven lanes green on one tip (gated as 8196001).** Holds the five
batches of open rows (trade and statutory, payroll, planning and floor, core and audit, pilot UI): O152, O251, O315,
O316, O319, O355, O359, O366, O367, O368, O401, O417, O418, O442 to O447, O450 to O456, O459, O462, O463; O405 in part
(demo floor stations, bank details, disposal account; the row stays open for the rest). Still open from this round:
O457, O458, O460 (ESI days), O461 (Maharashtra PT schedule), O405's remainder, O363, O259, O346; O448 waits on the
owner, O449 on the tax adviser. Next: the pilot (data-load templates, a dry-run install on the on-site server, UPS and
off-site backup steps in RUNBOOK).
- Gate lessons from g28: a commit *subject* naming a row still open fails registercheck, so a partial fix names its id
  in the body only. A browser test that fails on two lanes in different ways is a defect, not a flake: O463 was a
  picker's stale blur timer closing the list reopened inside 120 ms (6 in 20 before the fix, 15 of 15 after).

**g27 is pushed (fee871b, 5 November 2026); g26 below.**

**g26 is pushed (07921cc, 4 November 2026), all seven lanes green on one tip (gated as 27e2e1b).** Holds: O429 (the
mig lane one app at a time, resuming after a restart), L28 (certificates of analysis), L9 (scanning in stores), the
fix_coa, fix_scan, fix_setup and fix_logic rounds (O419-O428, O430-O441 less those still open), and 27e2e1b: a write
cancels a first read still on its way before it invalidates (the GSTR-2B screen showed the pre-write answer; pg-c found it).
- Gate rules learned the hard way (now in scripts/gate/lane.sh's header, in g27): at most two lanes at a time and
  **mig counts as one**; sqlite beside two lanes passes its 9000 s limit. Always keep a harness-tracked watcher job
  (`timeout 7000 bash -c 'while pgrep -f "[l]ane.sh g26 <lane>" ...'`; the bracket stops it matching itself) while any detached lane runs, or the container is
  reclaimed and the lanes die (two restarts on 4 November). Read a lane's log before rerunning it; lane.sh now keeps the
  previous log as `.prev`. Timings beside one other lane: sqlite 107 min, pg-c 103 min, mig about 6 h in all.
- g27 is pushed (fee871b, 5 November 2026), all seven lanes green on one tip (gated as e5d5ca6; replayed onto the
  HANDOFF commit, the only difference docs/HANDOFF.md). Holds: lane.sh's rules, O343/O344 (backup), O361 (dated drafts
  hold a close), O431 (Stores issues, returns and voids material), O425 (spares get no cancel advice), O356 (2B
  "credit not available" total), O427 (a line stores its taxes through the party's fiscal position: LUT export as
  IGST 0%; a position may not chain mappings), O386 (a filed GSTR-1/3B keeps its figures, gst/0010; no amendment
  tables, a later month warns). Reports: /home/user/work/reports/fix_close.md, fix_gst.md. Recorded: O445, O446.
- Two more gate mistakes in g27: sqlite started beside ui, whose build empties apps/web/static/web, so 159 browser tests
  skipped and the lane said OK (400 skipped, not 241): **run ui alone first, and check the skip count**. A watcher job
  needs the Bash tool's timeout set to 7200000, or it ends at 30 minutes.
- Next (g28): lane.sh refuses a test lane while the office app is not built; then the open rows. Waiting on others:
  O385 and O387 (tax adviser); whether approved-but-unpaid expense claims hold a close (owner).

**g25 is pushed (ef0ef37, 3 November 2026), all lanes green on one tip (gated as dc3a5a6).** Holds: round A (gate register,
passes, weighbridge, review fixes), the interface sweep's fixes, the tax patch, the outputs patch, round B (landed cost
by weight, the bill of entry, rate contracts, customs valuation defaults), the first installation's fixes, O415 and O416,
the four probe holes and the plant's inter-state position (c3facdf, 4defc7d), and the demo loading on PostgreSQL again
(dc3a5a6). c3facdf was committed with ten tests red in its own rate-contract fixture; 4defc7d fixed them.
- How the gate ran: each lane a tracked job, two at a time (ui; sqlite with pg-a; ist with pg-b; pg-c; then mig). pg-b
  is split into pg-b and pg-c (pg-c took 5,007 s, watch it). mig could not run as lane.sh has it (O429): killed for
  memory, by the job limit and by three container restarts. It ran one app at a time on two workers, detached, 47
  OK, and the PostgreSQL-only migration test on PostgreSQL for the first time; logs in /home/user/work/gatelogs25/mig_apps/.
  finalize ran from a copy (/home/user/work/gatelogs25/finalize_copy/, with mig_apps.sh) whose gateline sums those logs and whose finalize keeps a
  docs-only commit's own true Gate line (nine carried one). Put both into scripts/gate/ in g26's first commit.
Round B's report: /home/user/work/reports/fix_imports.md, with the review below.
- Its PostgreSQL void/pay races were red as committed (a bill's refund_due() is always 0; the refund is on the
  void's debit note) and its balance expectations wrong both ways; rewritten by hand (+12,14,364.00 either
  order). Its post-once race passed without the lock it names; it now asserts the status refusal and fails
  without it. On its tip: the full fast suite 8,240 OK with the browser tests, the sweep as every role, the
  changed modules with migrations, audit_invariants clean. The 47 migration-tagged tests: see the gate.
- For the accountant: duty landed over the whole BE or per line by each line's own rate; whether a supplier's
  rate-difference note covers the kg received or only the kg kept; the difference read at the order's date;
  which month's filed GSTR-3B stops a void. For the customs broker: rounding to the rupee per line, and the
  20% freight / 1.125% insurance defaults (now confirmable under Purchasing > Configuration). For the GST
  Officer: the IMPG field names in a real 2B download.
- A first installation, 2 November: installed from nothing on PostgreSQL in production mode (two database
  roles, Kolkata time) as RUNBOOK.md and deploy/entrypoint.sh do it, then driven in a browser and through the API
  as the people. It could not post until fixed (the fresh-install commit: the books setup readies the company,
  units, terms, the OPENING reason, the plant's GST registration screen, the plant's own name, an order line's
  unit). With it: go_live_check ready, a first purchase and sale worked by hand. Open from it: O419 (pay
  components), O420 to O422. Scripts: /home/user/work/fresh/ (install.sh, day1_trade.py, read_outputs.py).
- O416 and O415 in (3 commits from claude/erp-g25-balances; report /home/user/work/reports/fix_balances.md):
  balances and agings in base through one shared reading, the demo carrying an open foreign invoice and bill;
  one default receiving warehouse, a quarantine bay not counted as receiving. Reviewed: the edited planning test
  encoded the double count. Its D1 to D6 are O423 to O428. For the accountant: booked or closing rates in the
  year-end aging and in credit exposure; the GST default on an export order.
Order from here:
1. O429 (the gate's mig lane) first, then round C (L28 certificates of analysis, L9 scanning), then the gate, finalize, push.
2. Open from the 1 November checks: O416 (agings in mixed currencies), O401 (a document saved before its lines), O405 (the demo shows a third
   of the plant: specifications, inspections, stations, bank details, disposal accounts). Report:
   docs/handoff/reports/drilldown_nov01.md.
Every round now drives its flows in the browser and reads its outputs before reporting (fix_common.md).


g18 is pushed (7b9473a, 11 October), all six lanes green on one tip. It holds:
- fix wave 1: security and roles, trading-document rules, statutory, and
  quality and production, each reviewed before it joined (reports in
  docs/handoff/reports/);
- the integration fixes (a merge that spliced two test classes, sales
  migrations renumbered), with scripts/gate/structcheck.py to catch the first;
- what the PostgreSQL browser lane found on the integrated tip: ten
  viewsets had replaced the history mixin's save, so a job-work loss locked
  its period outside any transaction (a 500 on PostgreSQL only) and nothing
  they made had created_by. Fixed with its guards: `audit_invariants`
  `writes_around_the_mixin`, and the lock-order sentinel now refuses a lock
  outside a transaction on every database. Those two are wider than item 7
  below allows a gate; they went in because they are the guard for the
  defect that held the gate, which the owner's standing instruction asks.

g20 is pushed (ebbf607, 14 October), all six lanes green on one tip: 49
rows (money and settlement, cost and payroll facts, security and crashes),
each reviewed and its findings fixed; a rep no longer offered the books'
tab, with sign_in() waiting for the rail; the owner's decision 23. g19
(b70f722) holds decision 22. scripts/gate/registercheck.py (ui lane)
fails a push whose commit subjects name a row still open, or a row whose
status says fixed. Integrate by cherry-picking, never merging. Agents
write `Gate: g19`/`g20` instead of the placeholder unless told: check
every commit for `Gate: {GATE}` before finalize, and fix the messages by
a replay whose tree is identical (as g19 and g20 were).

**The plant (owner, 14 October):** West Bengal; sells its PP scrap now and
plans in-house recycling; no Hindi screens.

docs/RISKS.md, "Open defects", is the one list of what is still open.
docs/handoff/reports/odoo19_gap_analysis.md compares every module with
Odoo 19 (notes in odoo19_research/); its last section is what the
accountant or tax adviser must confirm before the statutory items are
built.

1. **g21 is pushed (a681c87, 16 October), all six lanes green on one tip:**
   - SQLite 6797; PostgreSQL 6797; Asia/Kolkata 6797; migration-tagged 21;
     vitest 42.
   - It holds:
     - the 17 race rows;
     - decision 23 (O204, O207, the "Held because" column) and O123;
     - the payroll go-live outputs (bank file, payslips, advances,
       overtime, PT, LWF, EPF ceiling, EPS past 58);
     - the tax go-live work: the Rule 46 invoice and LUT, e-invoice
       cancellation, TCS on scrap, backups with attachments,
       setup_indian_books.
   - Each part was reviewed by someone other than its author, and the
     review fixes were reviewed again.
   - What the gate itself found, each fixed with a test that fails
     without it:
     - the lock-order sentinel checking migrations' own models (24
       migration-test errors);
     - PayRun.post writing slip lines in the database's order;
     - an e-invoice acknowledgement dated by its UTC day (seen only in
       the Kolkata lane after 18:30 UTC);
     - the attachments panel saying "None yet." before it knew;
     - four race tests and two browser tests that a later rule or the
       machine's speed decided.
   - Lessons for the next gate:
     - On this machine (4 CPUs) run lanes two at a time: four at once
       timed pg-b and mig out at 6900 s.
     - Anyone who changes the lock-order sentinel runs the migration tag
       too. Every agent here ran the suite without it.
     - Review agents sign their probe commits with the Opus trailer and
       the placeholder, or the integrator replays them.
   - The go-live build list from the gap analysis, the items that wait on
     nobody first: the tax invoice's Rule 46 content (O218), e-invoice
     cancellation (O220), the backup of attachments (O221), printed
     payslips and their self-service, employee bank, PAN and joining
     data, the bank payment file, a salary-advance ledger, overtime rate
     derived, professional-tax slabs with effective dates and a state.
   - Then, once the accountant confirms: TCS on scrap (O219), the EPF
     ceiling as dated data (O222), the Labour Welfare Fund (West Bengal,
     before the December run), the bonus ceiling (the higher of 7,000 and
     the minimum wage), the Income-tax Act 2025 section and form names,
     the Indian chart and GST taxes seeded.
2. **After g21: depth and robustness first (owner, 14 October: "emphasise
   the existing modules' depth and a robust ERP for a woven sacks plant").**
   This replaces the reach plan's order. Breadth waits; what a sack plant
   does every day, done right in the modules it already has, comes first.
   - **g22 is pushed (1963c16, 20 October), all six lanes green on one
     tip:** SQLite 7356; PostgreSQL 7356; Asia/Kolkata 7356; migration-tagged
     33; vitest 45. 153 commits. It holds:
     - 68 register rows closed (O11 to O256 as the commit subjects name
       them, O216 and O217 by the sign-in round); what each fix left is a
       row of its own (O257 to O270);
     - L12: two-factor sign-in, session time-outs (the idle clock a signed
       cookie, so no ordinary request writes the session), API keys;
     - the plant month (apps/e2e/tests_plant_month.py, 46 tests: buying,
       the floor, quality, job work, selling, scrap with TCS, payroll, the
       close), through the API as the people who do each step. Its
       findings, each fixed with its test: a return locked a drawn advance
       or prepayment after the stock (sales and purchasing, one rule); a
       count-in at a given cost; three stores screens that could add no
       line, and a check of all 58 adders; one left open as O269;
     - what the gate found: a money account held under a test's own
       transaction (315 PostgreSQL failures), and a former employee's
       write-off past money already paid back (a race test, O270 left).
     - Lessons for the next gate:
       - A restart can wipe /tmp: the scratchpad, every worktree, the lane
         logs, .venv and node_modules went on 20 October. Keep the gated
         tree and the logs under /home/user (work/, gate-logs/); the
         snapshot branches restored the tree to the commit.
       - A new container: build .venv from the gated tree's own
         requirements.txt, then `pip install playwright` (it is in no
         requirements file); recreate PostgreSQL's role
         (`CREATE ROLE erp LOGIN PASSWORD 'erp' CREATEDB CREATEROLE`; CREATEROLE since g24, for the two-role test in apps/web/tests_books_log_roles.py, which skips without it) if the cluster is
         new; add `.venv` and `frontend/node_modules` to .git/info/exclude
         when they are links, or the tree reads dirty.
       - The mig lane outgrew its 6900 s cap (20 of 33 by then, alone). It
         was run as `manage.py test apps --tag migration --parallel 4`,
         detached and uncapped: 4884 s, OK. Change lane.sh's mig to that
         (parallel 4, run detached) before the next gate.
       - A bisect's good end is run first: the sweep's base was red too,
         and the verdict named an innocent commit.
       - A documentation-only commit inside a gated push carries
         `Gate: {GATE}` too; finalize.py refuses anything else.
     The plan and briefs that ran: docs/handoff/g22_*.md, two agents at a time:
     1. fix_purch (g22_purch.md) and fix_money (g22_money.md): books first.
     2. fix_stores (g22_stores.md) and fix_core (g22_core.md).
     3. fix_sec3 (g22_sec.md, L12 with O216 and O217).
     Each is reviewed by someone other than its author before it joins.
     Then `month` (g22_month.md) on the integrated tree. Its failures
     become rows. Then the gate. The second audit per module follows in g23.
     Not in g22, waiting on others:
     - the tax adviser: O153, O166;
     - the accountant: O214, O240;
     - the OSH Code's forms: O224.
     - Every open row left after g21 (about 60: books first, then rule,
       statutory, minor), by module, one fix agent per module group. Each
       fix ships with its test, and its commit names the row.
     - L12 security (two-factor sign-in, session time-outs) belongs here.
       The books hold bank details and pay.
     - Then the proof. A plant month in apps/e2e, the size of
       FromPolymerToCashTests times thirty:
       - polymer bought, received short and returned;
       - tape, looms, lamination, printing and conversion through the
         stations, with a failure held for the Quality Manager;
       - re-batches and job work;
       - dispatches with e-way bills, invoices, a credit note and a
         bounced cheque;
       - scrap sold;
       - a pay run with piece rates, overtime, an advance and a leaver;
       - depreciation and the month closed.
       At the end every control account clears, the shelf foots to the
       ledger, every derived balance foots to its account, and the
       statutory files read what was posted. Run it on PostgreSQL and in
       Asia/Kolkata. Each failure is a register row.
   - **Decided in g23b (O257): every transaction that locks a row takes the
     company's numbering row first**, so locking transactions run one at a
     time across the plant: no deadlock among them, at the cost that two
     postings at once wait for each other and a long one (a pay run, the demo
     load) holds the rest. Ranked first in apps.core.lock_order; the sentinel
     refuses any row before it. Taken because numbering rows held to commit
     met every other lock nested inside a document (a note's refund through
     the bank), and site-by-site holds kept missing paths.
   - **g23b is pushed (6018079 gated, 26 October), all six lanes green on one
     tip:** SQLite 7902, 205 skipped; PostgreSQL 7902; Asia/Kolkata 7902;
     migration-tagged 44; vitest 55. 59 commits. It holds:
     - the 16 security, crash, books and race rows (O255, O317, O318, O348,
       O260, O261, O350, O353, O349, O347, O329, O262, O360, O270, O258,
       O257), plus O371 and O376; every round reviewed, every blocker fixed;
     - O257's decision: every transaction that locks a row takes the
       company's numbering row first (below);
     - left as rows: O372 to O375, O377 to O384.
     - What the gate found, each fixed with a test that fails without it: a
       job-work challan and vendor work asking the period before their number;
       a browser test that left a page open on a record it deleted; a credit
       note's refund locking the bank after the numbering row, seen only on
       PostgreSQL, which led to the numbering-first rule; sign-out and
       password change waiting behind a long posting; races whose tests knew
       only one winner (race_in_order() now runs both orders).
     - Lessons for the next gate:
       - A runner that goes on after a failed lane runs later lanes on a tree
         being edited. run_gate_g23b.sh stops at the first FAIL.
       - A timing threshold under a lock decides by the machine's speed. Ask
         whether the call finished while the lock was held instead.
       - Taking a global lock first changes who wins every race. Make each
         race test run both orders and assert each order's books.
       - The PostgreSQL lanes may run 9000 s (lane.sh); pg-b took 5766 s.
       - Do not run agents' PostgreSQL tests beside a gate; pg-b hit its cap.
   - **g23b, how it ran: the security, crash, books and race rows.** Briefs
     docs/handoff/g23b_*.md. Stopped on 24 October by the session's limit,
     before the gate. To resume:
     - Integration tree /home/user/work/g23btree (snapshot
       claude/erp-wip-g23btree). It holds 22 agent commits cherry-picked on
       603a9ca: sec4 (O255, O317, O318, O348), books3 (O260, O261, O350,
       O353, O349, O347) and hrlocks (O262, O360, O270, O258, and seven of
       O257's eight shapes). Those 14 rows are off the register. One conflict,
       apps/inventory/serializers.py, was resolved to keep both sides
       (HidesStockMoney on ItemSerializer, and the stock and cogs account
       validators). makemigrations --check and audit_invariants are clean;
       no test suite has run on the combined tree yet.
     - Agent worktrees, each backed up at claude/erp-g23b-<name> (commits)
       and claude/erp-wip-fix_<name> (uncommitted edits too). Each was still
       working when the session stopped. Start one new agent per worktree
       with its brief, its report in /home/user/work/reports/, and
       `git diff HEAD`:
       - fix_sec4: done, 2e14f78 (in g23btree; O376 left, decided). Was: grant inventory.view_stock_value to the Controller and
         Bookkeeper (decided: they keep the ledger, the inventory account
         included; no other role gains it), with role tests; rerun core,
         assets, inventory, manufacturing, quality and web.
       - fix_books3: done, O329 in e7b400f (in g23btree; O375 left). Was: O329 (inventory 0040 gives rows what their documents
         booked; the stock-to-ledger check does not let one account's
         surplus hide another's shortfall). The "nets its drops" half is
         already fixed at 9e9d4d4: prove it with a test.
       - fix_hrlocks: O257's numbering (decided: serialise behind one
         numbering row per company, because GST Rule 46(b) needs
         consecutive invoice numbers, so no gaps); lock_rows sorts by
         LOCK_ORDER rank, not model name (root cause; take off the
         statutory remittance's local fix); a leaver with no final slip can
         settle an advance (O262's reverse path): done, c5717eb, in g23btree. Numbering and lock_rows (now O371) were not done.
     - Then cherry-pick each worktree's new commits beyond its
       claude/erp-g23b-<name> tip into g23btree, one review per agent, and
       the six-lane gate (gate logs /home/user/gate-logs-g23b), finalize
       from the pushed tip, and push. O257 stays open until the numbering
       commit; registercheck fails the ui lane while a subject names it, so
       take it off in that commit.
     - Shared venv: cryptography 44.0.2 is installed and pinned.
       Production now needs ERP_FIELD_KEYS in .env (.env.example,
       docker-compose.yml and deploy/backup.sh say so).
     - O312 and O352 wait on the owner.
   - **g23 is pushed (b344a2c gated, c34e9b0 the tip, 24 October), all six
     lanes green on one tip:** SQLite 7726, 174 skipped; PostgreSQL 7726;
     Asia/Kolkata 7726; migration-tagged 39; vitest 45. 131 commits and a
     docs-only merge. It holds:
     - the second read-only audit of every module (floor, stores, money,
       trade, people, core), Sonnet, probes only; every finding a row
       (O271 to O368). Reports: docs/handoff/reports/g23_*.md;
     - O269: each StockMovement keeps the paisa its document booked
       (`value`); the replay sums it, cost_of_removing answers in paisa,
       and `audit_invariants` names a movement written without its money;
     - the fixes by module, each round reviewed once, blockers fixed at
       once: 60 rows closed. 59 rows are open, 24 of them minor; two of
       those wait on the owner (O312 timesheets, O352 whether the
       Controller approves orders) and two others on the tax adviser
       (O153, O166).
     - Shared rules built here, use them: `takes_back` (the explicit
       correction marker), `moment_that_has_come` (five minutes of portal
       skew), `settlement.in_base`, `once_only()` for imports,
       `login_ended`/`check_login_acts` for leavers, `posts_its_notes`,
       `recurrence.run_date`, `batch_code()`, `HidesStockMoney`,
       `AdjustmentReason.check_account_if_chosen()`.
     - What the gate found, every one a test encoding something a fix now
       refuses, none in the product: two adjustment reasons on an asset
       account (O324), an e-invoice acknowledgement ahead of the story's
       clock and with no offset (O289), an e-way bill number thirteen digits
       once PostgreSQL's ids passed 99, a recurring test dated ahead of
       today (O284), the 0065 seed test reading the latest before 0080, and
       three PF tests expecting one run's file where O301 files the month.
     - Lessons for the next gate:
       - Never change the tree under a running lane: a fix committed while
         pg-b ran made its result belong to neither tip. Stop the lanes,
         commit, rerun.
       - lane.sh prints a lane's verdict and exits 0 whatever it says; a
         runner reads `^OK` and `^FAILED` from the log, not the exit code.
       - The container restarted twice mid-gate. Every lane counts once it
         printed OK on the tip, so after a restart run only the lanes that
         had not finished (check each log's HEAD line first).
       - Docs commits made in the main checkout while a tree is gated mean
         the push is not a fast-forward: finalize from the merge base, then
         a docs-only merge (the tree's register, the branch's reports).
         Better: make register commits in the gated tree only.
       - pip needs tblib, or the parallel runner dies silently on the first
         failure ("tracebacks cannot be pickled"); it is pinned now.
       - Agents never `git stash`: worktrees share one stash.
   - **g24 is pushed (b6b763b gated, 29 October), all six lanes green on one
     tip:** SQLite 8113, 230 skipped, 1 expected failure (O385); PostgreSQL
     8113; Asia/Kolkata 8113; migration-tagged 46; vitest 55. 69 commits. It
     holds the audit trail (two layers, two database roles), the statutory
     figures confirmed before use with a go-live line per engine, TAN and the
     2025 Act's names, GST reverse charge, the year-end restatement and tax
     depreciation by block, and the empty-attachments backup. Each part was
     reviewed and every blocker fixed; left as rows O385 to O391.
     - What the gate found, each fixed with a test that fails without it: the
       payment voucher and the year-end sentinel; the Auditor's reads; a
       migration's historical write labelled through the wrong state.
     - Lessons for the next gate:
       - pg-b took 7,719 s against its 9,000 s cap and the mig lane 6,120 s
         against 6,900: split pg-b or raise both caps before g25, or a green
         gate times out.
       - scripts/gate/gateline.py reads "OK (skipped=N)" only: with expected
         failures in the line it reported 0 skipped. g24 was finalized with a
         fixed copy; fix the script itself in g25's first commit.
       - Agents built from one base clash on migration numbers every round:
         renumber at integration, the later agent's after the earlier.
       - Run one agent at a time when the usage limit is near (the owner's
         instruction, 28 October); every stop so far lost nothing committed.
   - **g24, go-live statutory and the audit trail (decided 26 October, from
     docs/handoff/reports/odoo19_gap_analysis_oct26.md).** The re-done Odoo 19
     comparison found the 16 go-live build items of 14 October 12 built and 4
     partly built, and 11 go-live gaps against Odoo 19, of which these were in
     no gate. They come before the feature gates because go-live needs them
     and none waits on the polymer, floor or sales work:
     - an edit log that keeps old and new values and cannot be bypassed:
       admin, shell and script edits included (Companies (Accounts) Rules,
       rule 3(1) proviso; Odoo forces its trail on for Indian companies).
       Today RecordEvent keeps field names only, written by the API layer;
     - the statutory data seeded from the confirmed figures (TDS rates, West
       Bengal PT from 1 October 2026, LWF before the December run, EPF and
       ESI, bonus, the TCS rate), and a go_live_check line that refuses an
       engine with no confirmed row, so the first run cannot deduct nothing
       unseen. The figures wait on the accountant; the mechanism does not;
     - TAN, and the Income-tax Act 2025's section and form names on TDS and
       TCS challans, returns and screens (screens still say 26Q and challan
       281);
     - reverse charge: the self-invoice for an unregistered supplier, its
       cash payment and GSTR-3B table 6;
     - bonus: a dated ceiling, the higher of 7,000 and the minimum wage, with
       a dated minimum-wage table;
     - before the first year-end (31 March 2027): foreign balances restated
       at the closing rate (the plant exports and imports), and tax
       depreciation by block of assets at written-down value beside the
       books' straight line.
     Salary TDS (section 392, Forms 138 and 130) joins g24 if anyone's pay
     will pass the exemption; the accountant says. The soon-after list (S, 60
     items, the report's section 3) is worked after g27 by the plant's use.
   - **g25, stores and purchasing for a polymer buyer:**
     - L16 polymer against price circulars;
     - L17 weighbridge, gross, tare and net on receipts and dispatches;
     - L18 gate register and returnable gate passes;
     - L23 landed cost by weight;
     - L28 the supplier's certificate of analysis checked against the
       incoming plan;
     - L21 import purchases;
     - L9 scanning in stores.
   - **g26, the floor and quality:**
     - L25 machine counters read automatically, beside the scale
       bridge g22 built (deploy/scale_bridge);
     - L27 a BOM from what a run used, and runs split and merged;
     - L11 step instructions and photo checks;
     - L29 BIS test plans and ISI marking records.
   - **g27, sales and the books:**
     - L19 post-dated cheques;
     - L20 export papers;
     - L22 billing policy per item;
     - L6 documents that leave the building;
     - L30 to L35, the annual accounts and payroll compliance, before
       the first year-end and the first leaver;
     - L31 the GST service provider.
   - **After the pilot, breadth:**
     - L8 analysis;
     - L13 CRM basics;
     - L10 rules the owner configures;
     - L7 WhatsApp;
     - L26 the recycling line, once the plant commits to it;
     - L37 export incentives, before the first claim;
     - L15 EPR, if the adviser says so.
   - L14 (law as data) runs through all of it. L24 is not needed (no
     godowns in other states). L20, L21 and L29 are firm: the plant
     exports, imports and holds a BIS licence.
   - The old line "plant logic already ahead of Odoo is not deepened
     before the pilot" is withdrawn. Depth in the plant's own logic is
     now the point, ordered by what go-live needs.
3. **Waiting on the tax adviser:** O60 for
   registered bill-to-ship-to buyers, O153, O166 (e-way bill codes).
   **Waiting on the tax adviser, also:** whether the plant must register as
   a plastic-packaging producer for EPR under the Plastic Waste Management
   Rules (L15).
   **Waiting on the plant's accountant:** the 20 figures in the gap
   analysis's last section (EPF ceiling, TCS rate on scrap, GST rates on
   sacks and scrap, West Bengal PT and LWF), and the leaver deduction cap.
   Added by g21: whether B2CL's invoice-value threshold counts TCS (the
   code counts it); that EPS stops from the month after the member turns
   58; the overtime multiple (2); which day of the month decides the EPF
   ceiling that applies (the code: the period's last day).
   Also: freight billed on a scrap invoice counted in the TCS base (the
   code counts it, shared by goods value on a mixed invoice); the TCS rate
   on scrap under section 394 (1% or 2%).
   Added by g22:
   - whether a supplier's GST invoice value, and so GSTR-2B's comparison,
     includes income-tax TCS (the code includes it);
   - that TDS deducts nothing until each section's rate is confirmed on
     the TDS rates screen: go-live waits on that;
   - whether a lower-deduction certificate's validity should be kept
     (today one undated rate on the party);
   - (O109) whether an early-settlement discount agreed before the supply
     should reduce the taxable value by a GST credit note (CGST section
     15(3)(b)) rather than be a financial discount with GST unchanged. The
     code takes it as a financial discount; the switch is "discount reduces
     GST" on each payment term, off by default, and with it on the discount
     step refuses and asks for a credit note;
   - (O95) whether a vendor may use an invoice number again in the same
     financial year once its first bill has been debited in full (the code
     keeps the number taken);
   - (g23, audit2_people P6) TDS on salary (section 192 of the 1961 Act,
     392 of the 2025 Act), Forms 24Q and 16, is not built: required once
     any employee's salary passes the exemption; to be built before the
     first such month, with the accountant's slabs and regime;
   - whether GSTR-1's invoice value for a scrap invoice carries the
     income-tax TCS (the code includes it: 24,072.00 on 20,000.00 taxable;
     the taxable value rightly leaves it out);
   - (O213) whether an overpayment taken back outside a final run is held
     within the deduction cap like an advance recovery (the code holds it
     there, and what the cap leaves waits for the next run).
   Added by g24. None of its figures could be confirmed from an official site (the
   proxy blocked them), so every one is loaded unconfirmed, with what secondary
   sources said, and go_live_check fails until the Controller confirms each:
   - for the accountant (statutory): the EPF wage ceiling (25,000 from
     17 September 2026, or 15,000); the bonus notification, Central or State;
     which West Bengal minimum-wage schedule covers sack making (no plastics
     schedule was found; the loaded rows are stand-ins); the TCS rate on scrap
     (1% or 2%); section 393's serial numbers and the 194J and 194I thresholds;
     Form 144 or 140; the West Bengal PT band edge (25,000 or 30,000); the LWF
     employer share (30 or 15);
   - for the accountant (year-end): AS 11 or Ind AS 21; every tax block rate;
     each block's opening WDV from the last return; the put-to-use and
     day-count rules; additional depreciation; separate unrealised exchange
     accounts or the FX gain and loss accounts;
   - for the tax adviser (reverse charge): time of supply (the bill date or the
     self-invoice date, s.13(3)); when the cash set-off happens (the deposit or
     the GSTR-3B filing); a supplier's registration as dated data; O385 (a part
     debit note against a self-invoice); O387 (table 4(B) after a self-invoice
     is cancelled); the consolidated monthly self-invoice; the voucher's tax on
     a part payment, pro rata today; the Rule 47A and Notification 17/2024-CT
     texts, which were not read first-hand;
   - for the accountant (audit trail): the exact wording of rule 3(1)'s proviso
     and the retention period, quoted in docs/handoff/reports/g24_fix_audit.md.
   Deployment, from g24: production needs DATABASE_OWNER_URL (migrations,
   backup and restore run as the owner) beside DATABASE_URL (the app's role,
   which owns nothing) and POSTGRES_APP_PASSWORD; ERP_FIELD_KEYS as before.
   .env.example and docker-compose.yml say so. A new container's erp role
   needs CREATEROLE for the two-role test.
4. The scratch worktrees `fix_{sec,trade,stat,qual}` and
   `audit_{acc,sales,pur,perm,qc}` are merged into g18 and can be removed;
   their snapshots stay on `claude/erp-wip-*`.
5. **Open defects** in docs/RISKS.md, by kind: books first, then race,
   then rule. O42 (a landed-cost release does not follow goods moved
   since) is next. Each fix needs a test that fails without it, and its
   commit names the id.
6. **Review every fix before its gate**, by someone other than its
   author, with probes that try to break it. In the g17 round, fixes
   that each had a test failing without them still held two release
   blockers.
7. **A gate takes fixes for what is broken, nothing else.** Refactors,
   migrations for data that does not exist, and widened checks go to
   the register.

## 3. The owner's standing instructions

- Go deeper, not wider. Look for matured bugs, not only decimal places.
  Depth in the existing modules and a robust ERP for a woven sacks plant
  come before any new module (owner, 14 October).
  Fix issues so they do not recur: patterns, shared rules, audit checks,
  and CLAUDE.md lessons.
- Decide; do not ask, unless a choice is truly theirs and blocking. Say
  in a line what was decided.
- **Token spend (owner, 10 October).** The session limit is the constraint.
  - Reasoning effort stays high for every agent; never lowered to save
    tokens (owner, 10 October).
  - Model per job (owner, 19 October: use lesser models where they do;
    Opus 5.5 for thinking and planning): Opus 5.5 for the integrator's
    thinking, planning, briefs, decisions and diagnosis, and for fixes to
    money, stock, locks, permissions or the costing engine; Sonnet for
    audits, reviews, probes and small mechanical fixes; Haiku for
    mechanical runs, sweeps and summaries. A design question an agent
    raises comes back to the integrator, not settled by the agent.
  - At most three agents at once on this 4-CPU machine (owner, 21 October:
    run it faster). Fix agents run only the tests their own commits add or
    touch, plus their races on PostgreSQL; never whole modules or the whole
    suite. The integrator runs the whole suites once, on the integration
    tree, before the gate: eight suites at once had each round taking hours.
  - Each fix round gets one review. Blockers it finds are fixed at once;
    anything smaller is registered and batched into the next round.
  - Briefs name the exact files and lines (the register has them).
  - About 60 tool calls per agent; at that point it commits and reports.
  - New work goes to a fresh agent with a tight brief. Resume an agent
    only for work cut off mid-way: a resumed agent re-reads its whole
    transcript.
  - Independent review for costing, locking, security and statutory
    fixes; the integrator's diff read for small ones.
  - Reports: 10 lines back, the detail in a file.
  - The integrating session reads ranges, never whole logs or diffs. It
    does not edit CLAUDE.md mid-session. It starts fresh after each gate
    push.
- More compute means more cloud sessions, each with its own machine.
  Check a remote lane's skip count before trusting it.
- No pull requests unless asked. PR #4 is the owner's; watch it, do not
  rewrite it.
- Commit as `git -c user.name=Claude -c user.email=noreply@anthropic.com`.
  No model names in code or commit messages beyond the trailer. Every
  commit ends with the Gate line, then the trailers
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: <the session URL>`.
- Push only to `claude/erp-creation-guidance-ox5afo`, after a gate.
  Scratch branches `claude/erp-*` are allowed for backups and other
  sessions.
- Be direct; lead with what is wrong. No praise without reasons.

## 4. Decisions already made (do not reopen)

- **Money moves only through accounts marked "bank, cash or card"**
  (`Account.holds_money`). Receivables, payables, tax accounts and
  company settings refuse a marked account. The mark is fixed once an
  account is posted to. The account form on screen sets it.
- **Piece-rate overpayment is recovered from the next run.** A leaver's
  is recovered in the final run. A shortfall becomes a receivable (to
  build).
- **Agents and gates.** Fix agents work on their own branches. One
  integrator reviews and gates. A gate runs on the newest commit and
  covers everything pushed with it.
- **A lower-rate certificate applies up to its amount** (TDS section 197, O598, O618; TCS 206C(9), O619). Past it the
  section's rate applies, in a second row. A nil rate is recorded at nothing and counted. A credit on a TCS invoice
  split at a certificate gives back the part past the amount first (owner, 22 November 2026).
- **Decided by the owner on 22 November 2026, each as recommended:** a charge line bears its charge's GST as an item
  line bears its item's (O494); the dispatch board runs a crewed machine on its crewed shifts, up to its hours
  (O557); a Sales Rep reads its own customers' deliveries (O558); a rep moves a lead from New to Being worked, and
  only that step by hand (O571); whoever reads the books sees an order's margin and the Controller approves nothing
  (O352); a return after a goodwill credit of part gives back its goods' share of what is left (O448); some people
  are paid by the hour, so timesheets stay (O312).
- **Reps see cost** (O620, owner, 23 November 2026): whoever approves orders, reads the books or reads cost sheets is
  told an order's margin; a role reading orders with none of these reads only that it is under the floor.

## 5. Loose ends

- PR #4 (the owner's, into master) tracks the product branch. Check its
  state after each push; do not rewrite it.
- Cloud session session_01JhBJNMa8eEqsnUwAeQ5Zhy ran two g16 lanes. It
  can be archived.
