# w123-int: waves 1, 2 and 3 integrated, made green, squashed, and reviewed

**Tip:** `9d40576d` on `claude/erp-w123-int`. These five commits are on `6b0c0a2c`:

| Commit | Subject |
|---|---|
| `2b0295f2` | w3 review: each TDS statement is named for its quarter on the server, and the screens ask it (O967) |
| `6181d295` | w3 review: a duty bill is raised in rupees, and the scrip's take-back is refused behind a restatement (O966) |
| `48a0c26d` | w3 review: each step the squash carried is run there and back again by a migration test |
| `ac8fa7b6` | w3 review: finalize.py refuses a tip holding the squash guard until origin has the tag it sends a database to |
| `9d40576d` | RISKS: O969 registered, the 27Q statement has no 2026 form named, so a 27Q from April 2026 is refused |

- **Fixed:** integ-1 and F1 (one defect, O967), SQ1, SQ2, and F2 (with O966).
- **Refuted:** none.
- **Registered:** O969.
- **Before the push:** `git push origin pre-squash-2026` must go first. This run pushed nothing.

Branch `claude/erp-w123-int` in `/home/user/work/w123-int`. Nothing pushed, no other branch moved, no `git stash`.
Scratch and logs are in `/home/user/work/calc_w123/`.

## 1. The integration

The tree is the pushed product (`d5f9b1e4`) with waves 1 and 2 (the w12 integration) and wave 3's five areas
(gst, acct, trade, portal, fix), picked in dependency order (pick logs `pick-*.log`). That makes 314 commits on
`d5f9b1e4` up to the green tip `e27f4937`.
- Conflicts came up in `frontend/src/app/groups.ts` (gst, trade) and `apps/accounting/tests_restatement.py`
  (acct). Each was resolved by hand and the pick resumed.
- `2348b790` numbered gst's migrations after acct's and trade's.
- `8dc33599` put `apps.portal` in the PostgreSQL lane pg-c, here and in CI.

## 2. Register rows

- Registered:
  - `72adecbb`: O881 to O883, three failures that wave 3's areas left on their own tips.
  - `32337b5d`: O884 to O965, from wave 3's reports. The draft numbered them O881 to O962; they were renumbered
    by three.
  - `a637763d`: O966, a duty bill takes the customs party's currency.
  - `201c8c9f`: O967, wave 3's TDS screens name the forms by their 1961 numbers.
  - `e240fb4f`: corrected O922.
- Fixed, each in its own commit naming the id, row off in the same commit. 23 rows: O881, O882, O883, O884,
  O888, O889, O894, O895, O901, O902, O903, O905, O911, O923, O925, O926, O935, O936, O938, O939, O941, O942,
  O951.
- This review took off O967 and O966 (section 5).

## 3. Green fixes

The whole suite on the integrated tree:
- `suite0.log`: "Ran 11465 tests" "FAILED (failures=9, skipped=318, expected failures=1)".
- Five commits fixed what it found, each a defect or a test that had been decided wrongly:
  - `2f4553d2`: an e-way bill update keeps its PIN code as from_pincode.
  - `7ad2723b`: the gst tests' logo fixture.
  - `8afb6f01`: the purchasing guard's money probe.
  - `c1b28703`: a quotation's sections and notes are asked only of whoever may read them.
  - `e27f4937`: the office photo test's temporary folder.
- `suite1.log` and `suite2.log`: "Ran 11479 tests" "FAILED (failures=1, skipped=318, expected failures=1)".
- The one failure left was `apps.web.tests_statutory_names`, registered as O967 without bending the test. The
  green stage therefore ended one failure short, and the review says so (integ-1, F1).

## 4. The squash of 2026 (O879)

Commits `7f0286af` to `6b0c0a2c`.
- The script and its classification of every special operation. The tag `pre-squash-2026` was put on
  `420a39c7`, the last commit with the old history.
- `e0d9e358`: `scripts/squash_migrations.py` replaced 635 migrations (2,420 operations) with 23 fresh ones
  (1,579).
  - Of 107 special operations, 14 were carried, 22 written again by makemigrations, and 71 dropped.
  - The carried ones went into each app's last `00NN_squashed_2026_special`: core's guarded rights and numbering
    row, gst's 13 figures, purchasing's customs default and obligation rules, sales' realisation period, the
    trigram indexes, and web's books change log.
- `fedf78f1`, `0dd1f17f`: step tests go with their steps. A database stopped part-way through the old history is
  refused (check core.E879, and by `migrate` itself), and sent to the tag.
- `ecf4feec`: `migrate purchasing zero` no longer reads a table it has just dropped.
- `61bc1f95`: the fresh build test asks for wave 3's carried seeds.
- `6b0c0a2c`: the build cost that remains, measured and registered.

Proofs on PostgreSQL (`calc_w123/sq/logs`):
- (a) A database built by the fresh history against one built by the old history at the tag: tables 506/506.
  The catalogue and the normalised dump match, apart from column order and dropped-column slots
  (`compare.log`).
- (b) Apps migrated back to zero and forward again, on copies of the fresh build (`zero.log`): gst, 4
  migrations unapplied, and the whole history, 11. Each run gave exit 0 and `migrate --check` exit 0. The
  catalogue and the normalised dump then differ from the fresh build by "0 lines".
- (c) A copy of the old-history database migrated with the new code migrates nothing. The catalogue,
  normalised dump and rows each differ by "0 lines", and makemigrations says "No changes detected"
  (`proof_c.log`). A database one migration short is refused, naming the tag (`guard.log`).

This review did not change the squash or any squashed file. Its one new migration is accounting
`2027_alter_duedaterule_obligation_alter_tdsstatement_form`, numbered by makemigrations past the squashed numbers.

## 5. The review findings, and what each became

Each finding was reproduced before anything was changed. Reproductions and probes are in `calc_w123`.

### integ-1 and F1, one defect: O967. Confirmed and fixed in `2b0295f2`

**Reproduced.** At 6b0c0a2c, `apps.web.tests_statutory_names` gave "Ran 3 tests ... FAILED (failures=1)" with
"First list contains 8 additional elements". These are the eight lines the reviewers named: DueDateForm.tsx:5
and :6, TdsChargeForm.tsx:10, TdsStatementForm.tsx:4 and :5, and registry.ts:1413, :1581 and :2407.

**The cause was on both sides.**
- The screens wrote the forms' 1961 numbers.
- The server labelled 24Q/26Q/27Q/27EQ the same for every period. A quarter of 2026-27 read Form 26Q where
  statutory/names.csv names Form 140.

**Fix.**
- The stored keys stay, with plain labels.
- `accounting/tds.py` names each statement from names.csv on its quarter's last day (`statement_name`, through
  `statutory_names.name_on`).
- 27Q has a key now (`nonresident_tds_return`, Form 27Q under the 1962 Rules). Its 2026 form is the tax
  adviser's to give (STATUTORY_REVIEW.md section 11, question 4). Until then a 27Q for a quarter from 1 April
  2026 is refused, beside the form, with nothing saved.
- `name_on` refuses to carry a 1961 name past the day the 2025 Act applies.
- Three GET endpoints serve the choices: `tds-statements/forms/`, `tds-charges/forms/` and
  `due-dates/obligations/`.
- Every row reads its name for its quarter: `form_label`, the charge's `on`, the 234E memo, and the calendar.
- TdsStatementForm, TdsChargeForm and DueDateForm read their choices from the API. registry.ts's keywords say
  "quarterly statement".
- The test was neither skipped nor narrowed.

**Tests that encoded the defect were rewritten to names.csv's names.** These were tests_tds_charges' "Form 26Q,
Apr 2026 to Jun 2026", tests_duedates' 27Q label, and the browser test's owed rows.

**Revert probe.** With the server files at HEAD: "Ran 58 tests" "FAILED (failures=5, errors=1, skipped=2)".
With the fix:
- the touched modules: "Ran 81 tests" "OK (skipped=2)";
- the browser tests: "Ran 6 tests" OK;
- tsc clean, vitest "174 passed (174)", and the build.

**A new migration, accounting `2027_alter_duedaterule_obligation_alter_tdsstatement_form`.** It changes
choices only, was numbered by makemigrations, and touches no squashed file.

### SQ1: confirmed, plus one more the reviewer missed. Fixed in `48a0c26d`

**Reproduced.**
- At 6b0c0a2c no test migrates through gst 0003, purchasing 0002 or sales 0002 special. Only comments name them.
- The deleted classes are in the history at 420a39c7: `ObligationRulesLoadedMigrationTests`,
  `RealisationPeriodLoadedMigrationTests`, and gst's `tests_figures_migration.py`.
- Core 0042's numbering-row test (`Migration0042Probes`) also went with the squash. Core 0002 special's
  `make_the_row` was asked by nothing.

**Fix.**
- `apps/core/tests_squash_guard.py` `ThroughTheSquashCase.through()` reads the carried rows four times: back
  past the special migration, forward, back again, and forward again. It reads them through the historical models
  and always leaves the database at the end.
- Retargeted and tagged migration:
  - gst `FiguresCarriedAsDatedRowsTests`: the 13 rows, each confirmed.
  - purchasing `SeedsCarriedMigrationTests`: the two obligation rules and the 0087 customs default the reviewer
    asked for.
  - sales `RealisationPeriodLoadedMigrationTests`.
- Core's test uses the same helper and asks for the numbering row too.
- `EveryCarriedStepIsRunTests` maps every special migration that runs its own code to its migration test.
  - Those migrations are core, gst, purchasing, sales and web.
  - The trigram migrations run `apps.core.trigram`'s code and are compared by the fresh build.
  - At 6b0c0a2c it fails with "FAILED (errors=3)", naming the three missing tests.

**Proof.**
- With forget_them, unload, unload_rules, unload_period and make_the_row each made to do nothing: "Ran 4 tests
  in 357.289s" "FAILED (failures=4)".
- Unmutated: "Ran 4 tests in 389.499s" OK.

### SQ2: confirmed. Fixed in `ac8fa7b6`

**Reproduced.** `git ls-remote origin 'refs/tags/*'`: exit 0, 0 lines. The tag is here, annotated, on 420a39c7.
Nothing a pusher reads said it must go: HANDOFF.md did not mention it, and the README's push step pushed only
the release tag.

**Fix.**
- `scripts/gate/tagcheck.py`: for a tip holding `apps/core/squash_guard.py`, the tag the guard names must be here,
  in the tip's history, and on origin at the same commit. Otherwise it says to push the tag first.
  - Run on this branch it refuses with "origin does not have it: `git push origin pre-squash-2026` first, then
    the branch".
- `finalize.py` asks it before writing any Gate line.
- The README's push step and HANDOFF.md say the tag goes first (420a39c7).
- `scripts/gate/tests_tagcheck.py`: 10 tests on scratch repositories with a bare origin. The ui lane and CI run
  them with the gate's own tests: "Ran 71 tests" OK.
- **This run pushed nothing. The tag must be pushed with the next push of the branch.**

### F2: confirmed. Fixed with O966 in `6181d295`

**Reproduced.** With licences.py's reverse() ask deleted, tests_restatement and tests_licences gave "Ran 45 tests
in 87.378s" OK, exit=0.

**Root cause.** The ask could only refuse because of O966. A duty bill took the customs party's default currency.
With the O966 fix reverted, a dollar customs party's duty bill reads `(<Currency: USD>, Decimal('83.25000000'),
...)`: rupee figures read as dollars.

**Fix.**
- The duty bill is raised in the base currency. This takes O966 off the register.
- BillScripPayment's docstring says neither ask refuses a duty bill raised since. Both still refuse for one
  raised before in dollars, which stays as posted.

**Tests.**
- A dollar customs party's bill is in rupees at rate 1, and a restatement of 8 Oct leaves the payment and its
  take-back of 7 Oct alone.
- For a dollar bill as the old code raised it, the restatement refuses:
  - the payment of 7 Oct;
  - the take-back on 7 Oct, with nothing reversed (amount due, the scrip's 1,180.00, the use unreversed).
  - Taken back on 9 Oct, it is.
- Revert probes:
  - without the reverse() ask: "ValidationError not raised";
  - without the currency: the tuples differ.
  - Each gave "Ran 5 tests" "FAILED (failures=1)".

### Nits

None given.

## 6. Final checks, on the tree with all four commits

- The whole suite on SQLite (fastsettings, --exclude-tag migration, --parallel 4, nice 5, detached):
  "Ran 11502 tests in 5462.115s" "OK (skipped=318, expected failures=1)" (`suite3.log`).
- audit_invariants: "No invariant findings.", exit=0.
- makemigrations --check: "No changes detected".
- Migration-tagged tests of the touched apps:
  - SQLite, default settings: core, gst, purchasing and sales gave "Ran 4 tests in 389.499s" OK. accounting has
    none.
  - PostgreSQL (the fresh build, with accounting 2027 applied, and the books log; `pg_mig.log`): "Ran 2 tests
    in 508.969s" OK, on databases this run made and dropped.
- Frontend: `npx tsc --noEmit` exit 0; `npx vitest run` "45 passed (45)", "174 passed (174)"; `npm run build`
  exit 0.
- `scripts/gate/registercheck.py 57248f7c HEAD`: exit 0, "register: 0 row(s) named fixed and still open".
- `scripts/gate/tagcheck.py HEAD`: refuses, as it should until the tag is pushed ("origin does not have it").
- The committed tip's apps, scripts, frontend/src, statutory, config and .github are byte for byte the tree the
  suite ran on. Only docs/RISKS.md differs, by O969's row.

## 7. Left for the next step

- Push `pre-squash-2026` before the branch (SQ2). finalize.py now refuses otherwise.
- O969: the 2026 name of the 27Q statement is the tax adviser's (STATUTORY_REVIEW.md section 11, question 4).
  Until it is named, no 27Q from 1 April 2026 can be recorded. It is registered as a statutory confirm row
  (`9d40576d`, documentation only).
- The gate on this tip: every lane. The whole suite on PostgreSQL and under Asia/Kolkata was not run here. Of
  the PostgreSQL tests, only web's migration-tagged ones ran.
- A cosmetic slip of mine in `2b0295f2`: `apps/accounting/tds.py` has no two blank lines between
  `statement_choices()` and the `STATEMENT_TAX` comment. It is whitespace only, and the suite and
  audit_invariants pass. I left it rather than rewrite a commit.
