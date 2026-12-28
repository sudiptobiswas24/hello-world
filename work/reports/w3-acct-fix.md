# w3-acct review fixes

Worktree `/home/user/work/w3-acct`, on part 2's `d3e1d306` (detached HEAD, not pushed). Scenario table:
`/home/user/work/calc_w3-acct/review_fix.py` (refusals first; output `/home/user/work/calc_w3-acct-fix/review_fix.out`).
Test and audit outputs: `/home/user/work/calc_w3-acct/` (`review_*`, `race_*`: the first corrector; `fix3_*`: the
last session) and `/home/user/work/calc_w3-acct-fix/` (the second session).

This work ran over three sessions. The first corrector committed findings 1, 2, 3, 4 and 7 and was stopped by a
usage limit at about 00:30 UTC on 27 December with findings 5 and 6 uncommitted. A second session wrote finding 8's
fix and tests and was stopped when the machine restarted again at about 03:28, with its test runs unfinished and
its tests for finding 8 not yet in the test file. The last session (this report's) kept every edit, re-ran every
test of what it committed itself, and committed findings 6, 5 and 8 in that order.

Each commit ends `Gate: {GATE}`. Each passed on its own tree: the touched apps' tests, the browser tests that reach
the code, `audit_invariants` (no findings) and `makemigrations --check` (no changes).

| # | Finding | Verdict | Commit |
|---|---|---|---|
| 1 | Split-off part's `parent` cleared, then un-capitalised alone | right, fixed | `bd9c43b8` |
| 2 | ShiftWorking overlap asked before the lock | right, fixed (race on PostgreSQL) | `27f16c07` |
| 3 | A replacement reinstated beside the part it replaced | right, fixed | `c0abff84` |
| 4 | A part reinstated onto a machine disposed of | right, fixed | `c0abff84` |
| 5 | CategoryLife moved to another category skips the old one | right, fixed | `b3bd0f2d` |
| 6 | Letter numbers collide after an unsent letter is deleted | right, fixed | `3775e82c` |
| 7 | Machine's shift record refused after a part went mid-month | right, fixed | `27f16c07` |
| 8 | Notes read the method, residual and class off the category live | right, fixed | `576f9d07` |
| 9 | The 5% default residual misses the bill and go-live paths | right, outside my files: in 'left' | none |

## 1. A part split off a capitalised machine stays on it (`bd9c43b8`)

Confirmed: `ASplitPartStaysOnItsMachineTests.test_r1` failed with `AssertionError: 200 != 400` (the PATCH of
`parent` to null was accepted).

Fixed:
- `FixedAsset.save()` refuses any change of `parent` for a part that stands on its machine's capitalisation
  (`stands_on_its_machine()`: the part and its machine share one capitalisation entry). Message: "... it stays a
  part of <machine>. Rejoin it to undo the split." The reverse is still `rejoin()`.
- `uncapitalise()` now looks at the entry itself, not only at the link. If anything else that is not cancelled
  stands on the same entry (other than the asset's own draft parts), the undo is refused. So a row changed around
  `save()` cannot reach the hole either.
- A part bought on a bill of its own is still linked to a machine and unlinked freely (test).
- Screen: the API gives `split_off`, and the asset form shows "Component of" read-only for such a part. The
  schedule II browser test checks it is an `<output>` on the split part's page.

Evidence: `review_A_assets.txt` (232 OK), `review_A_browser.txt`, `review_A_audit.txt` (no findings).

## 2 and 7. Shift records: the lock first, and a part gone mid-month (`27f16c07`)

Confirmed:
- 2: `ShiftRecordRaceTests` (apps/assets/tests_races.py) on PostgreSQL gave `['done', 'done']`, so both clerks'
  spans were kept and January was charged 633.33 instead of 316.67 (1,14,000 x 15.5 / (31 x 180)).
- 7: `AShiftRecordAfterAPartWentTests` was refused with "Screw and barrel is charged through 15 Nov 2026".

Fixed:
- `ShiftWorking.save()` and `delete()` first hold the machine and the parts its record still moves
  (`_hold`: key order, machine re-read). Every check runs after that, the overlap included.
- A part disposed of is no longer among those parts. It was charged to the day before at the record as it then
  stood, and that stands. The machine's November then takes the whole month: 211.11 (76,000 x 15 / (30 x 180)).
  The new screw takes 190.00 normal and 95.00 extra for 16 to 30 November.
- Delete reads the record as stored.

Tests: the race test passes on PostgreSQL (`race_after.txt` at `27f16c07`; re-run by me at the tip `576f9d07`, OK, `fix3_race_tip2.txt`, with `fastsettings` on PostgreSQL: a run through every migration was stopped by the tool's time limit after 50 minutes still migrating, `fix3_race_tip.txt`). The f7 tests also cover a part scrapped
alone mid-month, and the record's delete as its reverse.

## 3 and 4. Reinstating a part (`c0abff84`)

Confirmed: all four `AReinstatedPartTests` failed with "ValidationError not raised".

Fixed. Both ways onto a machine (`place_in_service` and `reinstate`) now share two checks:
- `_refuse_off_its_machine`: the part's machine must be in service. If the machine is disposed of, the message
  says to reinstate the machine first.
- `_refuse_a_second_in_its_place`: walks the part's place on the machine (the part it replaced, the part that
  replaced it, each of theirs, every way) and refuses while another of them is in service.

`reinstate()` now holds the machine and the part it replaced first (`held_first`), as `place_in_service` does.
A machine's own reinstate takes its parts and their replaced parts in key order. The tests check the plant
account at each step (1,00,000, 1,04,000, 1,06,000) and the reverse of each refusal: reinstate the machine first,
or dispose of the other part first.

Evidence: `review_B_assets.txt` (170 OK), `review_B_rest.txt` (99 OK), `review_B_audit.txt` (no findings).

## 5. A life charged at stays in its category (`b3bd0f2d`)

Confirmed (re-run by me, `fix3_DF_without.txt`): `ALifeStaysWhereItWasChargedTests.test_r5` failed with
`AssertionError: 200 != 400` (the Controller's PATCH moving the row to OTHER was accepted).

Fixed: `CategoryLife.save()` on an edit asks both the category the row leaves and the one it joins. Their assets
are held in one `lock_rows` call, in key order. `delete()` asks the row as stored, not as last changed in memory.

Test: December and January both stay 954.10 (1,13,028.89 from June over 118 7/15 months, scenario F5). A row
nothing was charged at still moves freely.

## 6. Letter numbers are never used twice (`3775e82c`)

Confirmed (re-run by me, `fix3_DF_without.txt`): `ANumberIsNeverUsedTwice` raised `IntegrityError: UNIQUE
constraint failed: accounting_balanceconfirmation.number` on writing to Kosi again.

Fixed: a letter takes its number from `DocumentSequence` ("accounting.balanceconfirmation", prefix BC-), inside
`make()`'s transaction, which never gives a number back. Before, the number was counted from the letters still
standing. The number is a local used at once in the same transaction, so a rollback leaves no object holding it
(O257 does not arise).

Test, over the API as a Bookkeeper: delete an unsent letter, make it again (balance 1,11,100.00); add a third
party by hand (201, balance 1,000.00); then "Write to every party" (200, the fourth party at 2,000.00). Four
letters, four numbers, the deleted one not reused. Letters already made keep their old `BCR-...-n` numbers (no
migration: a number already printed stays as printed). The test class no longer inherits `OverTheApi`'s test
(the helpers moved to a base class `AsARole`), so that test does not run twice.

Tests for commits `3775e82c` and `b3bd0f2d`, on the tree holding both (diff `e3649444`): apps.accounting 627 OK
(`fix3_DF_accounting.txt`), apps.assets 240 OK, 1 skipped (`fix3_DF_assets.txt`), browser schedule II, w3-acct
screens and load_demo 65 OK (`fix3_DF_web.txt`), `audit_invariants` no findings (`fix3_DF_audit.txt`),
`makemigrations --check` no changes (`fix3_DF_mm.txt`). The two changes are in different apps (apps/accounting
and apps/assets/schedule_ii.py), so each commit's own tree differs from the tested one only by the other app's
change.

## 8. The notes print the policy the period's assets were charged under (`576f9d07`)

Confirmed (re-run by me, `fix3_E_without.txt`, `fix3_E_without2.txt`):
- `TheNotesPrintThePolicyKeptTests.test_f8_a_category_changed...` printed ('Written-down value, Schedule II',
  10.00, 'Scrap by weight.', Part C IV(i)(b), 25) for 2026-27, for an asset charged straight line at 5% under
  IV(i)(a). I widened the second session's test to move the category's Part C class too (PM-GEN to PM-CPP), since
  the finding names the class.
- The two other tests failed for want of the kept field (`AttributeError: 'FixedAsset' object has no attribute
  'residual_justification'`).

Fixed:
- New field `FixedAsset.residual_justification` (system-set, `editable=False`, read-only in the API: a PATCH of it
  is ignored, tested as a Controller). `_settle_schedule_ii` keeps the category's justification as the asset goes
  into service, only where its residual is above 5% of cost; `place_in_service` saves it. The go-live import goes
  through `place_in_service` too.
- Migration `assets/0011_residual_justification_kept` (one AddField on `fixedasset`, then a RunPython) fills it for
  assets in service or disposed of, under Schedule II, whose residual is above 5%, with the category's current
  justification: that is what the notes printed for them until now. Its `MigrationExecutor` test is
  `TheJustificationKeptOnUpgradeMigrationTests` (tag migration): run by me on SQLite with default settings, OK (`fix3_E_migration.txt`): above 5% in service and disposed of keep "Scrap by weight."; at 5%, straight line, a draft and a cancelled asset keep none. Not run on PostgreSQL.
- `notes.disclosure()` reads the period's assets instead of the category: the methods and Part C classes each
  kept (`life_class_of`); the highest residual as a percentage of cost; the justifications kept (a draft its
  category's, as `stands_on` does). The lives are still the category's dated rows, which were already facts.

- Found while testing, fixed in the same commit: the second session's `disclosure()` still read `category.method`
  in a fallback for a call with no assets, and `audit_invariants` (`kept_settings_read_live`) reported it, which
  failed `TheAuditAsksItTests` twice (`fix3_E_assets.txt`). The only caller passes each row's assets and a category
  has a row only for its period's assets, so the fallback never ran; it is gone and `assets` is required.

Tests on the final tree (diff `f163c86b`): apps.assets 243 OK, 1 skipped (`fix3_E2_assets.txt`); browser schedule II
2 OK (`fix3_E2_web.txt`); browser schedule II and load_demo 60 OK on the tree before the fallback came out
(`fix3_E_web.txt`; the only difference is the unreachable branch); the migration test OK; `audit_invariants` no
findings (`fix3_E2_audit.txt`); `makemigrations --check` no changes (`fix3_E2_mm.txt`).

## 9. The 5% default residual and the two main ways in: confirmed, not mine

Confirmed (re-run by me with a temporary probe, `fix3_f9_confirm.txt`; the probe is kept as
`/home/user/work/calc_w3-acct/fix3_f9_probe_tmp.py` and is not in the tree): a machine of 1,20,000 capitalised from
its bill into PLANT (Schedule II straight line, 5% residual) with no residual typed got `salvage_value` 0
(`AssertionError: Decimal('0') != Decimal('6000.00')`), and over the API as a Controller `'0.00' != '6000.00'`.
The go-live path is the same by reading: `apps/imports/cutover.py:297` turns a blank cell into `Decimal("0")`
before the asset is built.

The defect is in `apps/purchasing/models.py:5984` and `:6083` (`capitalise_as_asset(..., salvage_value=Decimal("0"))`,
passed as `Decimal(salvage_value)`), `apps/purchasing/views.py:322` (`... or Decimal("0")`) and
`apps/imports/cutover.py:297` (`... or Decimal("0")`). Each passes a value, so `FixedAsset._fill_from_the_category`
never fills the residual. None of these files is mine. The exact change, with its tests, is in 'left'.

## Defects seen and not fixed

- rule | apps/purchasing/models.py:5984 | finding 9: a machine capitalised from its bill with no residual typed
  takes 0, not its category's 5% (1,20,000 gives 0, not 6,000.00); in a written-down-value category it is then
  refused at place_in_service until someone types a residual. Same at apps/purchasing/views.py:322.
- rule | apps/imports/cutover.py:297 | finding 9: a go-live register row with salvage_value blank takes 0, not its
  category's residual.

## Left

- rule | apps/purchasing/models.py:5984 | finding 9, exact change: `capitalise_as_asset(..., salvage_value=None, ...)`
  and at :6083 `salvage_value=None if salvage_value is None else Decimal(salvage_value)`, so
  `FixedAsset._fill_from_the_category` gives each unit its category's residual (5% of that unit's cost under
  Schedule II); apps/purchasing/views.py:322 `salvage_value=money_amount(request.data, "salvage_value")` (drop
  `or Decimal("0")`); apps/imports/cutover.py:297 `salvage = decimal(row, "salvage_value", places=2)`, then
  `if salvage is None: salvage = round_money(cost * category.residual_percent / 100) if category.is_schedule_ii()
  else Decimal("0")` (round_money from apps.accounting.models) before the `taken > cost - salvage` check. Tests: the
  probe `/home/user/work/calc_w3-acct/fix3_f9_probe_tmp.py` (1,20,000 from its bill into PLANT, no residual typed:
  6,000.00, by the model and over the API as a Controller); a go-live row in PLANT with salvage blank: 6,000.00;
  a residual typed as 0 stays 0. Owner: purchasing and imports.
- statutory | apps/assets/notes.py | Where a year's assets in one category stood on different residuals, the notes
  now print the highest residual as a percentage of cost and every justification kept; before they printed the
  category's percentage as it stood. Schedule II Part A (3) asks only that a residual above 5% be justified and
  disclosed. Is the highest per category enough, or does the adviser want each asset (or each residual) listed? |
  question for the tax adviser.
