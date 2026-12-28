# w3-acct, part 1: Schedule II depreciation

Worktree `/home/user/work/w3-acct` (from ce0df551). Figures by hand: `/home/user/work/calc_w3-acct/schedule_ii.py`
(S1 to S9, refusals R1 to R16).

## What was built

- **Part C as dated data.** `UsefulLifeClass` (code, where Part C lists it, name, whether it earns extra shift) and
  `UsefulLife` (years from a day, with its source). `manage.py load_schedule_ii` loads 22 classes from 1 April 2014,
  each marked "unconfirmed" in its source until the accountant checks it against the official text (the text could
  not be read from this machine: the hosts were refused).
- **A category's life, dated.** `AssetCategory.life_class` (its Part C class), `residual_percent` (5 by default) and
  `residual_justification`; `CategoryLife` rows from the first of a month (left empty: Part C's life for the class
  that day; different from Part C: refused without the justification the notes print). A new row moves only months
  not yet charged; a row is fixed once a month at it is charged, and refused if dated into a charged or closed month.
- **Two new methods.** `schedule_ii_slm` (straight line, pro rata by days in a part month, total first and divide
  last) and `schedule_ii_wdv` (rate 1 - (R/C)^(12/L) to four places, base reset each 1 April). The legacy
  `straight_line` (whole months) is unchanged; demo and old tests keep it.
- **Residual 5% by default** for a Schedule II category: left empty, round(cost x 5%). Above 5% is refused unless the
  category carries the justification.
- **Extra shift.** `ShiftWorking`: spans of days (from, to, double or triple) on the machine, taken from the shift
  register; a span may cross a month end. Each month's extra is an entry of its own (`DepreciationEntry.kind =
  extra_shift`) beside the normal charge, never above what is left after it. Refused: a component (the record is
  the machine's and counts for its parts), a class marked NESD, days before in service or still to come, overlap,
  a month already charged or closed. Reverse: delete the span while its months are uncharged.
- **Components.** `FixedAsset.parent`. `split-off` takes a part off a draft with its own cost, life and a share of
  the residual by cost; `rejoin` is its reverse while both are drafts. The machine's in-service, disposal and
  reinstatement carry the parts; a part put in later with `replaced_part` disposes of the old part at book value on
  its day (`retired_by`), and reinstating the old part is refused while its replacement stands.
- **Disposal in the year** charges the sale month to the day before (`to_disposal`), reversed with a reinstatement.
- **The Companies Act schedule for the notes** (`GET /api/assets/assets/schedule/?start&end`, screen Accounts >
  Fixed asset schedule, Excel through `/api/web/export/`): per category gross block (opening, additions,
  disposals, adjustments, closing), depreciation the same way, net block, totals, and the policy disclosure
  (method, life against Part C's, residual, justifications, changes of life in the period).
- **Screens.** Asset categories (method, Part C class, residual, a Useful lives panel); Fixed assets (residual
  value, component of, replaces, Part C class, Split off a component, a Components panel whose draft rows carry
  Rejoin, a Shift working panel, extra-shift charges marked); Useful lives (Schedule II) list and page with Part C's
  lives. Rejoin is on the machine's Components panel rather than the part's page: done from the part's page, the
  page went on asking for a part that no longer existed (a 404 the browser test caught).
- **Roles.** Bookkeeper keys in shift working and reads lives; Controller dates lives, splits and rejoins.
- **Demo** (`apps/web/demo_w3acct.py`): PM-S2 on Schedule II, the second tape line EXT-2 typed in with its screw and
  barrel split off, in service from the first of the month after the books opened, a double shift from the 20th of
  the month before last to the 10th of last month, both charged through last month. It runs straight after the
  "Fixed assets in service" step, before the books step closes the months before the story (an opening on the day
  the books opened would otherwise fall in a closed month).

## Decisions worth knowing

- **`replaced_part`, not `replaces`.** The audit reads a field named `replaces` as a correction link, which must be
  dated by `correction_date()` and listed in core's `CORRECTION_LINKS`. A replacement part is not a correction of
  the old one: the old part did its work and is disposed of in its own right on the day the new one goes in, dated
  against itself by `dispose()`. Core is not my file, so the field is named for what it is. If the owner prefers
  the audit to know it by name, the core change is in 'left'.
- **`FixedAsset.KEPT_BY = ("statutory_class", "statutory_months")`.** These two read `category.life_class` live, on
  purpose: they say what Part C provides for the category today, for the disclosure, and are never posted. What a
  posted charge used (the life, the residual) is kept on the asset at its event.
- **Locks.** `rejoin` and `place_in_service` hold the machine and the part being replaced first, in key order
  (`held_first="_held_with_it"`); `reinstate` locks its parts and every entry it reverses up front, in key order,
  before reversing any (the lock-order sentinel found all three).
- **No data migration.** `0010_schedule_ii_depreciation` only adds models and fields; existing categories keep
  `straight_line` and nothing they compute changes. The residual percent is added at 5 but read only for a category on
  one of the two new methods.

## How to use it

1. `manage.py load_schedule_ii` (the demo runs it). Check each life against the official Schedule II.
2. Accounts > Asset categories: method "Straight line, Schedule II" (or written-down value), its Part C class, and
   a life from the first of a month in Useful lives.
3. A machine with a part of its own life: on its draft page, Split off a component, before Put into service.
4. Each month, before the depreciation run: on the machine's page, Shift working, Add days worked in shifts.
5. Year end: Accounts > Fixed asset schedule, From 1 April To 31 March, Excel for the auditors.

## Tests

Commit `5e4bc4d9` (detached HEAD in the worktree, not pushed), `Gate: {GATE}`. Every run with
`--settings=fastsettings --exclude-tag migration --parallel 1`; outputs in `/home/user/work/calc_w3-acct/`.

- `apps.assets.tests_schedule_ii`: 32 new tests, each figure from `schedule_ii.py` (a mid-month addition 337.78
  then 633.33/633.34; a sale in the year 194.09 for the part month, loss 6,322.58; a double shift across a month end
  112.37, 226.19, 204.30; triple shift capped at what is left; a component replaced, old part written off at
  17,625.00, new part 190.00 then 380.00; WDV rate 0.1810; a prospective change of life 974.24/974.25; the
  schedule footing), refusals R1 to R16 first.
- `apps.assets` (all): 230 tests OK (t3.txt).
- Other apps that build assets (web.tests, web.tests_checks, purchasing review/returns, imports exit/cutover,
  accounting year-end roles, e2e plant month/outputs, hr salary tax, core api number and roles, inventory gate):
  554 tests; one failure was the cutover test's list of refused methods, now four (rerun OK).
- `apps.web.tests_load_demo` (all): 57 tests OK, including the new demo test (EXT-2 4,200,000/210,000/180, the screw
  600,000/30,000/60, normal 66,500.00 and 28,500.00, the two extra-shift months, the schedule's PM-S2 row). The
  first run showed the line going into service on the day after the opening, not the 1st (67,215.05 = 66,500 +
  22,166.67 x 1/31): moving the story keeps the opening's day of the month, so the demo now uses the first of the
  next month.
- Browser (`apps.web.tests_browser_schedule_ii`, 2 tests, Controller and Bookkeeper, with figures 112.37, 226.19,
  1,50,000.00 / 7,643.00 / 1,42,357.00 and the Excel file) and `apps.web.tests_browser_assets`: 4 tests OK, also
  with `GATE_BROWSER_SLOWDOWN=4`.
- `npx tsc -b` clean; `npx vitest run` 170 tests OK; `npm run build` OK.
- `audit_invariants`: no findings. `makemigrations --check`: no changes. `screenkeys.py`: 838 writes, 0 refused.
  `names.py` clean. `depsaudit.py`: 0 refused.
- Not run: PostgreSQL and Asia/Kolkata lanes (the gate's); no data migration, so no MigrationExecutor test.
- The demo was checked through the API in `tests_load_demo` (as the demo's accountant), not clicked through on a
  loaded demo plant.

## Left

- purchasing | apps/purchasing/models.py:5984 | capitalise_as_asset defaults salvage_value=Decimal("0") and line
  ~6084 does Decimal(salvage_value), so a Schedule II category's 5% residual never applies to a bill-capitalised
  asset. Change: default salvage_value=None and pass None through; apps/purchasing/views.py:322 passes
  money_amount(...) or Decimal("0"): pass None when not given.
- rule | apps/purchasing/models.py:6014 | standing = self.assets.exclude(CANCELLED).count() counts a component split
  off a bill-capitalised draft (it carries bill_line), so the next unit of a multi-unit line cannot be capitalised
  after a split. Change: .exclude(parent__isnull=False, capitalisation_entry=F("parent__capitalisation_entry")).
- core (optional) | apps/core (CORRECTION_LINKS) | if the field should be called `replaces`, list
  "assets.FixedAsset.replaces" there as dated by the old part's dispose(); until then it is `replaced_part`.
- statutory | apps/assets/management/commands/load_schedule_ii.py | Part C's numbering, lives and NESD marks were
  loaded from memory of the text, marked unconfirmed, because www.mca.gov.in and incometaxindia.gov.in were
  refused here | question for the tax adviser: confirm each class and life against the official Schedule II.
- statutory | apps/assets/schedule_ii.py | "up to the date of sale" read as depreciation to the day before the
  sale | question for the tax adviser.
- statutory | apps/assets/schedule_ii.py | a part month is pro rata by days in that month (month share), not days
  over 365 | question for the tax adviser.
- statutory | apps/assets/management/commands/load_schedule_ii.py | extra shift is marked only on general plant
  and machinery, though Part C's note reads as every class not marked NESD | question for the tax adviser.
- statutory | apps/assets/schedule_ii.py | the 2014 transitional rule (an asset whose remaining life is nil on
  1 April 2014 goes to retained earnings) is not applied to assets brought in at go-live | question for the tax
  adviser.
- minor | apps/assets/notes.py | capital work in progress (a capitalised draft not yet in service) is shown in the
  gross block, not as CWIP on its own line.
- minor | apps/assets/models.py | a component's own life cannot be changed once in service, only its category's.
- minor | apps/assets/models.py | a replaced part that was never split off as a component cannot be retired by a
  replacement; it is disposed of by hand first.
- minor | apps/assets/models.py | a shift record arriving after its month is charged is refused by design, and
  nothing reverses one month's charge to let it in: such days are lost unless keyed before the month's run.
- minor | apps/assets/models.py | held_first locks the machine before its part; a part linked by PATCH to a machine
  created after it (part pk lower) would make the lock-order sentinel object.
- minor | frontend/src/modules/assets/FixedAssetSchedule.tsx | the default year start is worked out when the module
  loads, so a session left open across 1 April shows the old year until reload.
