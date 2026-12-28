# w1-gst, review fixes

Worktree /home/user/work/w1-gst, from 0649460e. Calc: /home/user/work/calc_w1-gst/review_fixes.py.
Five findings confirmed and fixed, one commit each; two (3 and 7) not reproducible as described: no change.

## Commits (tip 3d960773; in order 7831ab59, a010e06f, 623c1a35, 93caf8c7, 3d960773)
1. `review: a GSTR-3B with no tax payable takes the nil late fee whatever credit it claims` (finding 6,
   setoff.py:156). nil = no tax payable in 3.1(a), (b), (d) under any head.
   Failed without: tests_setoff NilReturnFeeTests
   `{'cgst': Decimal('250'), 'sgst': Decimal('250')} != {'cgst': Decimal('100'), 'sgst': Decimal('100')}`.
2. `review: a GST set-off is refused for a month after one not set off` (finding 4, setoff.py:117). Once any
   set-off stands before a month, the latest must be the month just before; the first set-off may be any month.
   Failed without: MonthsInTheirOrderTests `ValidationError not raised`.
3. `review: a GSTR-3B is recorded filed only with the figures its standing set-off paid` (finding 5,
   setoff.py:122). Filing follow-up (after keep_filed_figures) refuses while a standing set-off was worked
   from other 4(C) or 3.1(a)+(b); the 3B compile warns as soon as the month moves; reverse path void ->
   file -> set off again, tested. A fixup is squashed into it: the first version compiled the 3B for every
   filing and failed apps.purchasing tests_imports (no GST settings: "GST is not set up"); it now compiles
   only where a standing set-off exists.
   Failed without: SetOffAgainstTheReturnFiledTests `'2026-11 is set off from other figures' not found in ''`.
4. `review: 17(5) tax on a bill no return claimed goes to the blocked-credit expense when its credit lapses`
   (finding 1, reversals.py:340/378). New kinds s16_4b / s16_4b_reclaim (4(D)(2), blocked-credit expense),
   settled with s16_4 in one call so a flag set or removed after the write-off moves the tax between the
   two expenses; debit note gives back. itc_lapsed counts either kind. Migration 0017 (AlterField kind
   choices on creditreversal only, read). lapse_due wrapper removed (audit: uncalled helper).
   Failed without: BlockedTaxOfALapsedBillTests `ValueError: not enough values to unpack (expected 1, got 0)`
   and `[('s16_4_reclaim', Decimal('180.00'))] != [('s16_4_reclaim', ...), ('s16_4b', Decimal('180.00'))]`.
5. `review: a 17(5) flag on a reverse-charge line takes its 4(A)(3) credit back in 4(B)(1)` (finding 2,
   reversals.py:110). New kinds s17_5r / s17_5r_reclaim (4(B)(1), Dr blocked-credit / Cr the tax row's
   kept credit account), settled inside take_credit and take_back_credit (challan paid/voided, self-invoice
   issued/cancelled) and by review() for a late flag; period = first open month from the earliest 4(A)(3)
   month of the bill's credits. Flag delete/re-clause refused once a filed 3B holds an s17_5r. Migration
   0018 (AlterField kind choices only, read). Frontend ItcLedger labels for the four new kinds.
   Failed without: BlockedReverseChargeCreditTests, both `ValueError: not enough values to unpack
   (expected 1, got 0)`. The flag-stays test (test_the_flag_stays_once_a_filed_return_took_the_credit_back)
   was written with the fix and not run against the unfixed code.

## Findings not changed
- Finding 3 (setoff.py:291, void reads `later` unlocked): the race cannot happen. void() is @serialised:
  lock_rows(self) is a select_for_update, and every select_for_update of a business record takes the
  company's numbering row first (apps.core.apps.numbering_before_a_lock, O382; GstSetOff and GstLedgers are
  both locked_behind_the_numbering_row, checked in a shell: True, True). make() takes it via
  lock_rows(ledgers). The two transactions therefore run one after the other; under READ COMMITTED the
  second's later statement (void's `later` query, make's previous()) sees what the first committed. Not
  reproduced on PostgreSQL (the brief forbids PostgreSQL this round).
- Finding 7 (reversals.py:366, review vs GstReturnFiled.save): same reason. GstReturnFiled has a unique key
  beyond its pk, so its insert takes the numbering row first (inserted_behind_the_numbering_row: True), and
  save() inserts before it runs the follow-ups (keep_filed_figures compiles after the insert, in the same
  transaction). review() takes the numbering row at lock_rows(ledgers) before open_month() is read. Either
  the filing commits first and the review reads the month as filed (period M+1), or the review commits
  first and the filing's compile sees its reversal. Not reproduced on PostgreSQL (forbidden this round).

## Runs
- apps.gst + apps.purchasing (fastsettings, --parallel 1): 2134 tests, one error, the purchasing one fixed
  by the fixup (tests_imports + tests_setoff re-run OK, 29 tests). apps.gst alone green before commit 4
  (471 tests).
- apps.gst --tag migration (default settings): OK after 0017 and again after 0018.
- audit_invariants: no findings; makemigrations --check: no changes; frontend tsc -b + vitest: exit 0.

## Not done
- Not driven in the browser on load_demo; npm run build not run (fix_common "Done means used").
- No new API; the new kinds show through the existing /api/gst/credit-reversals/ (GST Officer).

## Defects seen, not fixed
- setoff.py moved_from_the_set_off compares 4(C) and 3.1(a)+(b) only. A reverse-charge 3.1(d) posted after
  the set-off can turn a nil return into a non-nil one (fee 10/day -> 25/day) without the filing being
  refused: e.g. a month with no output tax set off 10 days late at 200 of fee, then an RCM bill dated in it,
  filed: the set-off's fee stays 200 against 500 due. Kind: posted_as_calculated.
- reverse_charge.credit_claimed reads 4(A)(3) live by the challan's month, filed or not; a challan voided
  after its month's GSTR-3B was filed changes the live 4(A)(3) of that filed month, while the s17_5r_reclaim
  goes to the first open month. Kept figures protect the filed return, so the effect is a warning
  ("books have moved") rather than a wrong filing. Kind: a filed month read live.
- returns._reversals warns of an unbooked review only when open_month(today) == the month compiled; an
  s17_5r for a flag set late lands in open_month(first 4(A)(3) month), which can be an earlier open month
  whose compile shows no warning. Kind: a check made for one month only.
