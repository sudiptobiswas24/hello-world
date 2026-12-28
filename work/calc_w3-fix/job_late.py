"""
Drive defect B (part 2): the job view's late flag. A row is late when its run is still open and either expected after
the promise, or the line's promised day has gone with the line still owed. A line nothing is making is late once its
promised day has gone. A closed run is never late. Refusals: none (a report).
Fixture: line 1 promised 20 Sep 2026 on run a (no finish expected) and run b (run's own end 18 Sep); line 2 promised
25 Sep with nothing on a run.
"""
import datetime as d

P1, P2 = d.date(2026, 9, 20), d.date(2026, 9, 25)


def run_late(closed, expected, promised, on):
    overdue = promised < on
    return (not closed) and (overdue or (expected is not None and expected > promised))


def line_late(promised, on):
    return promised < on


cases = []
for on in (d.date(2026, 9, 15), P1, d.date(2026, 9, 21), d.date(2026, 9, 26)):
    a = run_late(False, None, P1, on)
    b = run_late(False, d.date(2026, 9, 18), P1, on)
    nothing = line_late(P2, on)
    order = a or b or nothing or line_late(P1, on)
    cases.append((on, a, b, nothing, order))
    print(on, "a", a, "b", b, "nothing-on-a-run", nothing, "order", order)
# the original test's run a: expected 22 Sep, read 15 Sep -> late; closed run expected 30 Sep -> never
print("a expected 22 Sep on 15 Sep:", run_late(False, d.date(2026, 9, 22), P1, d.date(2026, 9, 15)))
print("closed, expected 30 Sep, on 25 Sep:", run_late(True, d.date(2026, 9, 30), P1, P2))
# demo: SO-2026-00011 promised 15 Nov 2026, nothing on a run, read 27 Dec 2026
print("demo SO-00011:", line_late(d.date(2026, 11, 15), d.date(2026, 12, 27)))
