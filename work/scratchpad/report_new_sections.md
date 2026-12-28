## O736: a day is read against the norms its run was released to (NORMS_SHA)

**What was wrong.** The predecessor left this as a defect. Both reports read each stage's waste allowance, and a
tape's masterbatch and regrind, off the specification as it stood when the report was read. A specification is edited
in place, and the edit rewrites its bill. So lowering the extrusion allowance from 3% to 2.5% moved every past day:
yesterday's 8 kg lost went from 2.720 kg over its norm to 3.600 kg over. This is mistake 4 in CLAUDE.md, a setting
read live where a fact should be kept.

**What it does now:**
- `WorkOrder.norms` is filled in at release (`targets.norms_of`), alongside the recipe, and is never edited. It
  holds the waste per cent at each stage the specification states, and a tape's blend: the masterbatch and regrind
  item and per cent. Each figure is kept at its column's three places, not as typed into the object in hand.
- Both reports read the run's kept norms. A draft, or a run released before norms were kept, reads its specification
  as it stands, the way `WorkOrder.wip` falls back to the setting. Migration 0096 adds the field blank, so every
  existing run means what it meant before. No data migration was needed.
- Which stage a section does is still read off the section, because changing it corrects a classification rather
  than moving a figure.

**Tests.** tests_targets has 4 more tests in ADayIsReadAgainstTheNormsItsRunWasReleasedToTests, with figures from
calc_w2-mfg/o736_kept_norms.py:
- after the edit, E-1's day shift is still 6.67% against 3.00% (3.67 over), with masterbatch 2 and regrind 10;
- extrusion is still allowed 5.280 kg and is 2.720 kg over;
- a run released after the edit keeps 2.500;
- a run with no kept norms reads 2.50% (4.17 over), and wastage of 4.400 allowed and 3.600 over;
- the API sets none.

Two of my expected figures were wrong, not the code: I wrote 3.00 and 2.50, but the columns keep three places.

Checks before the commit:
- apps.manufacturing and apps.planning in full: SUITE_LINE, browser tests included.
- audit_invariants found nothing, and makemigrations --check found no changes.

## L29: BIS licence, scheme of testing and the ISI marking register (b63a23b8)

My predecessor made this commit after the report above was written. It is listed here so the report covers the tree.
- **Where:** apps/quality/bis.py.
- **What it holds:** the licence and its products; the scheme of testing by lot, by bags or by days; tests due and
  overdue; the marking register; and the records a BIS inspection reads, with Excel.
- **Marking:** the register refuses a lot whose tests are missing or failed. A marking is voided, never edited.
- **Tests:** apps.quality.tests_bis has 22 tests and tests_bis_browser 5, with figures from calc_w2-mfg/l29_bis.py.
- **RISKS.md:** L29 is struck in that commit.

## L25: machine counters, server side (8fd9f4ee)

My predecessor left this uncommitted with two tests failing. I fixed both, checked the work against CLAUDE.md and
committed it.

**What it does** (apps/manufacturing/counters.py):
- **Posting.** A "Counter bridge" login posts what a loom's pick counter or an extruder's kg counter reads, as a
  running total. That login can add readings and do nothing else, like the scale bridge's.
  - A total lower than the last standing one is refused.
  - A key posted again gets the first reading back, with a 200.
  - The machine is locked before its last reading is read.
- **Output.** The movement since the last reading becomes output of the run on the machine (`station.run_on`):
  - loom picks become metres of tube at the run's fabric specification (0.0254 m divided by picks per inch);
  - those metres become kg at the specification's weight per metre;
  - both specification figures are frozen on the reading, and the arithmetic totals first and divides last;
  - an extruder's counter already counts kg.

  When the machine is idle or on two runs, the reading is kept with the reason.
- **Counted, not booked.** Rolls and doffs are weighed and booked as before. The run's "Counted at the machines"
  panel shows what the counters say beside what was booked.
- **Reverse.** A supervisor records a counter reset or replaced; the next reading counts from the new figure. A
  supervisor can also void a wrong reading, the latest of that counter first, saying why. A reading is never edited
  or deleted.

**How to use:**
- Plant > Machine counters shows each counter's last reading.
- Plant > Counter readings lists them, with New for a reset and Void on each reading.
- A run's page has the "Counted at the machines" panel.
- The Production Supervisor resets and voids. The Process Engineer only reads.

**What I changed in the predecessor's work:**
- The bridge's POST replaced the history mixin's `create` without calling it, which audit_invariants
  (writes_around_the_mixin) reported. It now goes through `super().create()`: a `PostedReadingSerializer` hands it to
  `post_reading`, inside the mixin's transaction, with created_by stamped. A reset and a void stamp who did them.
- The browser test read the panel's cells while the table was still drawing its skeleton row, so it failed on the
  machine's speed. It now waits for text that only the reading shows. It is also green at GATE_BROWSER_SLOWDOWN=4.

**Tests:** tests_counters has 8 tests and tests_counters_browser 2, with figures from calc_w2-mfg/l25_counters.py:
- 50,000 picks are 127 m and 13.333336 kg;
- after a reset to nought, 30,000 more are 76.2 m and 8.000002 kg;
- so the run counts 21.333 kg, and 13.333 kg once the 30,000 is voided.

Also green: tests_station, tests_api, core tests_permissions and tests_roles, and web tests (206 tests), plus the
three browser modules that open a run (11 tests). tsc was clean and vitest passed 148 tests.

**RISKS.md:** I annotated L25 but did not strike it. The client that reads a counter at the machine is still missing
(see Left).
