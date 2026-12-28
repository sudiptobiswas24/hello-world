# w2-mfg part 1: O724 and O736 (plus L29 and L25, which my predecessors reached)

Worktree /home/user/work/w2-mfg (from a75aeb40). Calc folder /home/user/work/calc_w2-mfg. There are eight commits,
none pushed, and each was checked green on its own before it was made:

| Commit | Subject |
|---|---|
| ca82fdb7 | w2: O724 a cylinder's re-engraving restarts its life, and is voided when entered by mistake |
| ba8d6d3d | w2: O736 production targets, yesterday by machine, shift and operator against target and norm, and wastage by stage |
| 6958c43b | w2: O736 the run analyses no screen showed, each on a screen for whoever's data it is |
| 3d62088a | w2: the demo shows O736 targets against yesterday and an O724 re-engraving, one of them voided |
| b63a23b8 | w2: L29 BIS licence, scheme of testing by lot, bags or days, the ISI marking register and the records an inspection reads |
| 8fd9f4ee | w2: L25 machine counters, server side: loom picks and extruder kg posted by a counter bridge, counted on the run beside what was weighed |
| 137be200 | w2: O736 a day's waste is read against the norms its run was released to, not the specification as edited since |
| 8c4b4b62 | w2: L25 a run's counters against what was weighed off it, on the run's screen |

How the work passed between sessions:
- **First session.** It stopped part way and left its work in a copy with no git (calc_w2-mfg/devtree).
- **Second session.** It moved that work into the worktree (calc_w2-mfg/o736_port.patch), checked it, fixed it and
  committed the first four. It went on to L29, committed it, and was building L25 when a usage limit stopped it and
  the machine restarted.
- **This session.** I found L25 uncommitted with two tests failing. I fixed it and committed it (8fd9f4ee). I also
  fixed the one defect the second session had reported in O736 rather than fixed (137be200). Finally I gave a screen
  to the one analysis that still had none, the counters against booked (8c4b4b62).

Part 1 (O724, O736) is complete. L29 and L25 are area items from part 2 that my predecessors reached. L11, the WIP job
view by sales order, L27 and part 2's demo were not started (see Left).

## O724: a cylinder's re-engraving (ca82fdb7)

**What it does.** `ToolRenewal` (apps/manufacturing/tooling.py) records the day a tool came back from the engraver.
`Tool.used()` counts only usage booked on or after the last standing re-engraving. So `check_usable`, `remaining`,
`used_percent` and `wearing_out` all read the present engraving. No usage row is touched. `used_ever()` keeps the
whole history and `engravings()` splits it engraving by engraving.

**Refused:**
- a day still to come;
- a day before the tool was acquired;
- a day on or before the standing re-engraving;
- a retired tool, or one on order.

Recording one locks the tool first. It sets the tool available and keeps the status it had.

**Reverse.** `void(reason)`: the life counts from the one before again, and the tool goes back to its earlier status
unless somebody has moved it on since. Of two, the later is voided first. A re-engraving's day and tool are never
edited, and it is never deleted.

**How to use.** On a tool (Making > Tools), press Re-engraved. The process engineer and the planner may; the floor
only reads. Making > Re-engravings lists them, and Void is on each. The tool shows its Engravings, Re-engravings and
Used on panels.

**Tests:**
- tests_tooling: AReEngravingStartsItsLifeAgainTests and AReEngravingOverTheApiTests. Figures from
  o724_reengrave.py: 1,000 printed on an 800 life, then 300 after the re-engraving, leave 500 and 37.50%. A void
  reads 1,500 used and -700 left.
- tests_tooling_browser: driven as the process engineer and as the supervisor.

## O736: targets, yesterday against target and norm, wastage by stage (ba8d6d3d)

**What it does** (apps/manufacturing/targets.py):
- **ProductionTarget** is a dated rate. It says what one machine of a section, or one machine, should make in a
  shift or in a named shift. The most particular row in force answers. A target is superseded from a date, never
  edited, and can be deleted only before it comes into force. Refused: a target of nothing, a machine of another
  section, and a second row for the same slot and day. The section is locked first.
- **daily_against_target(day)** gives one row for each machine and shift:
  - what was made and spoiled;
  - waste per cent against the specification's norm, at the stage its section does (`WorkCentre.stage`, or else what
    the run makes);
  - the target and how much of it was met;
  - masterbatch and regrind per cent as issued, against the specification;
  - who ran it: the entry's own operator, else the roll's weaver or the doff's or bag count's operator.

  A machine with a target that booked nothing gets a row of its own. What a section booked with no machine named
  gets a section row with no target, so it is not left out.
- **stage_wastage(start, end)** gives one row for each stage and section: what came off, what was lost, what the
  specifications allowed, and the difference. All of these are shown in kg and in rupees as the entries booked them.
  Rupees show only to people who may see stock value.
- **`ProductionEntry.shift` and `.operator`**. Both can be set through the API and on the floor's entry screen, and
  the station's scrap, waste and seconds paths fill them in. An operator not employed on the entry's day is refused.

**How to use:**
- Plant > Targets (the planner sets them).
- Plant > Against target (yesterday by default; the floor reads it).
- Plant > Wastage by stage.
- A work centre's Stage field.

**What I changed in the predecessor's work:**
- The operator check read `is_working_on`, which is today's status, on every save. A draft whose operator had since
  left could then never be saved again. It now reads employment on the entry's day, and only when the operator or
  the day changes.
- Through-value in the wastage report is now built from the values each entry booked.
- The browser test expected "104.40%"; the screen convention trims zeros, so it now expects "104.4%".

**Tests:**
- tests_targets has 20 tests, refusals first. Figures from o736_daily.py: E-1 on days made 112 and spoiled 8, which
  is 6.67% waste against 3% and 93.33% of 120. L17 made 104.4 against 100, which is 104.40%. Masterbatch was 4.00%
  against 2%. Extrusion lost 2.720 kg more than its norm allowed.
- tests_targets_browser drives the screens as the planner, the floor and the supervisor, and checks wastage with and
  without rupees.
- The whole apps.manufacturing suite, 2,096 tests, passed on this tree before the section row was added.

## O736: the run analyses no screen showed (6958c43b)

calc_w2-mfg/get_actions.py lists GET actions in my apps that no frontend file names. Each analysis now has a screen,
open only to people with the permission its data needs:

| Analysis | Where | Who reads it |
|---|---|---|
| explosion, requirements, material_balance | a bill of materials: three panels | view_billofmaterials |
| material_variance, waste_against | a released run: two panels | view_workorder |
| against_actual | a cost version: Standard against the shelf | Controller |
| explain | Making > Why it costs that | Controller |
| rough_cut | a master schedule week | planner |
| capacity_report | a work centre: The coming week's load | view_workcentre |
| effectiveness | Machine effectiveness: The whole centre | view_workcentre |
| manning heads / manned_machines | Making > Crew on a day (endpoint now needs view_crewassignment) | planner, engineer, supervisor |
| cylinder_set | a print design: Its cylinder set | view_tool |
| wearing_out | Making > Tools wearing out | view_tool |
| bales.trace | a bale: Where each batch came from | view_bale |
| uncovered | Production > Orders nobody is making | view_workorder |
| still_out | Production > Job work still out | view_jobworkchallan |
| planning coverage | Production > Forecast against orders | planning.view_forecast |
| idle_energy | Plant > Electricity with nothing booked | view_energymeter |
| metres_on_hand | Production > Fabric in metres | view_fabricroll |

**Fixed along the way.** A bill's requirements, read with no warehouse named, asked `on_hand_at(None)` and showed
nothing on hand. They now read every warehouse.

**Tests.** Each screen has a browser test as the role that reads it, with its figures checked
(calc_w2-mfg/c_analysis.py), and a refusal test for a role whose data it is not:
- tests_analysis_browser, tests_analysis_more_browser and tests_analysis_floor_browser in manufacturing;
- tests_analysis_browser in planning;
- a wearing-out test in tests_tooling_browser.

One expected figure was my arithmetic, not the code. I worked the roll-up from lines each rounded to six places, and
it came out 0.000002 high. The code totals first and rounds once, and it was right.

Checks before the commit: 248 tests in the touched modules, apps.core.tests_permissions, apps.core.tests_roles and
apps.web.tests all passed. tsc was clean, vitest passed 148 tests, audit_invariants found nothing, and
makemigrations --check reported no changes.

## O736: a day is read against the norms its run was released to (137be200)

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
- apps.manufacturing and apps.planning in full: 2,534 tests OK (2 skipped), browser tests included.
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
- A run's page has the "Counted at the machines" panel, which lists each reading. Beside it is "Counted against
  booked" (8c4b4b62): readings, metres, kg, what was booked, and counted kg less booked kg. That difference is shown
  only where the run's item is stocked by weight. Tests: 13.333 kg counted against nothing booked is 13.333 over;
  against a 104.4 kg roll booked it is -91.067.
- The Production Supervisor resets and voids. The Process Engineer only reads.

**What I changed in the predecessor's work:**
- The bridge's POST replaced the history mixin's `create` without calling it, which audit_invariants
  (writes_around_the_mixin) reported. It now goes through `super().create()`: a `PostedReadingSerializer` hands it to
  `post_reading`, inside the mixin's transaction, with created_by stamped. A reset and a void stamp who did them.
- The browser test read the panel's cells while the table was still drawing its skeleton row, so it failed on the
  machine's speed. It now waits for text that only the reading shows. It is also green at GATE_BROWSER_SLOWDOWN=4.

**Tests:** tests_counters has 9 tests (8 at 8fd9f4ee) and tests_counters_browser 2, with figures from calc_w2-mfg/l25_counters.py:
- 50,000 picks are 127 m and 13.333336 kg;
- after a reset to nought, 30,000 more are 76.2 m and 8.000002 kg;
- so the run counts 21.333 kg, and 13.333 kg once the 30,000 is voided.

Also green: tests_station, tests_api, core tests_permissions and tests_roles, and web tests (206 tests), plus the
three browser modules that open a run (11 tests). tsc was clean and vitest passed 148 tests.

**RISKS.md:** I annotated L25 but did not strike it. The client that reads a counter at the machine is still missing
(see Left).

## The demo

apps/web/demo_mfg.py is called by one line in load_demo's floor-masters step. It adds:
- a stage for each section;
- targets (yesterday, LOOM-05 on days made 437.30 kg against 520, which is 84.10%);
- a rise for the looms that has not yet come into force;
- a re-engraving entered against the wrong atta cylinder and then voided, and the right cylinder's re-engraving.

Covered by tests_demo_mfg. With it, apps.web.tests_load_demo (every calendar variant) and tests_station_api,
which load the demo, passed (92 tests), and audit_invariants found nothing. The same commit drops three unused
imports from two test modules.

## Not run

- **PostgreSQL and race() tests:** none run, because the brief forbids PostgreSQL. Several paths lock their parent row
  before their checks, but no race() test proves it:
  - a re-engraving and a target lock their parent row;
  - a counter reading and a reset lock the machine;
  - a void holds the machine first.
- **The migration tag:** not run.
- **Data migrations:** there are none. 0093, 0094 and 0095 only create, and 0096 adds `WorkOrder.norms` blank, which
  keeps the old meaning. So no MigrationExecutor test is needed.
- **The whole suite:** not run, as the brief says. apps.manufacturing and apps.planning were run in full on 137be200
  and passed: 2,534 tests, 2 skipped, browser tests included. For 8c4b4b62 I ran the touched modules: counters,
  apps.web.tests, and the browser modules that open a run (48 tests). tsc was clean, vitest passed 148, audit was
  clean and makemigrations --check found no changes.

## Left

- **The counter bridge client (L25), which is outside my files.** It would be a new
  `deploy/counter_bridge/counter_bridge.py`, with a RUNBOOK and a systemd unit, on the scale bridge's pattern:
  - it reads a loom's pick counter or an extruder's kg totaliser (Modbus or a pulse input, set in config);
  - every N seconds it posts `{"machine": "<code>", "kind": "picks"|"kg", "value": "<running total>", "key":
    "<machine>:<kind>:<the reading's own sequence or timestamp>"}` to `/api/manufacturing/counter-readings/`;
  - it signs in with the "Counter bridge" login's API key;
  - it retries with the same key until it gets 201 or 200; a 400 saying "went backwards" waits for a supervisor's
    reset.

  Until it exists, docs/RISKS.md L25 stays open, annotated with what is built.
- **Doffs screen.** A fabric roll's doffs (`lot-trace/<id>/doffs/`) have no screen, because the lot screen is the
  stores area's. The exact change is in frontend/src/modules/stores/LotForm.tsx: add a panel titled "Tape on its loom
  while it was woven", with the lot-trace read permission, built as follows:
  - read: `/api/manufacturing/lot-trace/${id}/doffs/`, with rows `data.doffs`;
  - columns: doff, side, kg (quantity), loaded_at (clock).
- **A station's scale.** `stations/<id>/scale/` belongs to the tablet. It is not an analysis and gets no screen.
- **Counters in the demo.** The demo has no counter readings. load_demo calls demo_mfg in the floor-masters step,
  before any run is released, so readings posted there would count for no run. They need a call after the runs are
  released, which takes a second line in load_demo.
- **Part 2 items not started:**
  - L11: step instructions and photo checks;
  - the WIP job view by sales order;
  - L27: a BOM from what a run used, and runs split and merged;
  - part 2's demo additions.
- **Defects seen and not fixed:**
  - minor | apps/manufacturing/counters.py | A reading's whole movement since the last reading is counted for the run
    on the machine when it arrives. A changeover between two readings gives the new run what the old one wove.
    Small while the bridge posts every few minutes; the bridge should post once at each run's release and close.
  - minor | apps/manufacturing/targets.py | Which stage a section does is read live off `WorkCentre.stage`. Setting
    a section's stage after it has booked output re-reads its past days against that stage's norm. I left it on
    purpose, because the change corrects a classification. The norm figures themselves are now kept on the run
    (137be200).

The predecessor's defect (stage norms read live from the specification) is fixed in 137be200 and so is no longer
listed.
