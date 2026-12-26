"""
The demo's wave 2 manufacturing (O736, O724), called from load_demo's floor-masters step by one line.

It finds what it needs by code, so load_demo passes only its calendar:

- Each section says what it does, so the waste its specifications allow there is read against it: the tape line,
  the looms, the press and the stitching tables.
- What each machine should make in a shift, from a month back: the tape line 3,200 kg, any loom 480 kg and LOOM-05 on
  the day shift 520 kg (the most particular target answers), a stitching line 16,000 sacks. A rise for the looms from
  next week, when the new shuttles are in, is still deletable: it has not come into force.
- A re-engraving entered against the wrong atta cylinder and voided, and the right cylinder's re-engraving, so its
  life counts from that day while what it printed before stays on its first engraving.
- L11: the equipment register (LOOM-05 from Lohia, its warranty ending in 19 days; the tape line out of warranty),
  two faults reported from the stations (a squealing let-off still open, a dull cutter taken up as a job), and the
  weaving step's instructions and photo checks, which every fabric run released from now on asks.
"""

from decimal import Decimal as D

from django.apps import apps


def load(day):
    """`day(offset)` is load_demo's calendar: the plant's day `offset` days from the demo's today."""
    M = apps.get_model
    centre = {row.code: row for row in M("manufacturing.WorkCentre").objects.filter(
        code__in=("EXT", "LOOM", "PRINT", "CONV"))}
    for code, stage in (("EXT", "tape"), ("LOOM", "weaving"), ("PRINT", "printing"), ("CONV", "cutting")):
        centre[code].stage = stage
        centre[code].save(update_fields=["stage", "updated_at"])

    machine = {row.code: row for row in M("manufacturing.Machine").objects.filter(
        code__in=("EXT-1", "LOOM-05", "STITCH-1"))}
    day_shift = M("manufacturing.Shift").objects.get(code="A")
    kg = M("core.UnitOfMeasure").objects.get(code="kg")
    nos = centre["CONV"].capacity_uom
    Target = M("manufacturing.ProductionTarget")
    # Entered on the day they took effect: a target is never entered from a day gone by (O817).
    from unittest import mock

    with mock.patch("django.utils.timezone.localdate", return_value=day(-30)):
        for where, on, shift, quantity, uom, note in (
                ("EXT", machine["EXT-1"], None, "3200", kg, "The 120 mm line at its rated draw, less a die change"),
                ("LOOM", None, None, "480", kg, "Any six-shuttle loom, a shift"),
                ("LOOM", machine["LOOM-05"], day_shift, "520", kg, "The 50 cm loom on days, with its best crew"),
                ("CONV", machine["STITCH-1"], None, "16000", nos, "A cut-and-stitch line, a shift")):
            Target.objects.create(work_centre=centre[where], machine=on, shift=shift, quantity=D(quantity),
                                  uom=uom, valid_from=day(-30), note=note)
    Target.objects.create(work_centre=centre["LOOM"], quantity=D("500"), uom=kg, valid_from=day(7),
                          note="With the new shuttle wheels in")

    Tool, Renewal = M("manufacturing.Tool"), M("manufacturing.ToolRenewal")
    wrong = Renewal.objects.create(tool=Tool.objects.get(code="CYL-ATTA-1"), renewed_on=day(-20),
                                   reference="ENG/2026/118")
    wrong.void("Entered against colour 1; the engraver's note is for colour 2")
    Renewal.objects.create(tool=Tool.objects.get(code="CYL-ATTA-2"), renewed_on=day(-20), reference="ENG/2026/118",
                           notes="Chrome worn through on the sheaf; re-engraved and chromed")
    _floor(day, M)


def counters():
    """
    L25 in the demo (O875): each counter bridge has posted twice, the runs already released. LOOM-05's picks moved
    46,000 since its first reading, 116.84 m of the F-50 tube it is weaving (10 picks an inch) and 10.222226 kg at
    87.4891 g a metre; EXT-1's kilogrammes moved 419.750. The first reading of each starts its count: nothing before
    it to count from. Worked in /home/user/work/calc_w3-portal/part3_counters.py.
    """
    from django.apps import apps

    from apps.manufacturing.counters import post_reading

    readings = (("LOOM-05", "picks", "1204000", "1250000"), ("EXT-1", "kg", "58210.500", "58630.250"))
    # A reading holds its machine's row, and the step is one transaction: the machines in key order (apps.core.lock_order).
    keys = dict(apps.get_model("manufacturing.Machine").objects.filter(code__in=[row[0] for row in readings])
                .values_list("code", "pk"))
    for machine, kind, first, second in sorted(readings, key=lambda row: keys[row[0]]):
        post_reading(machine, kind, first, key=f"demo-{machine}-1")
        post_reading(machine, kind, second, key=f"demo-{machine}-2")


def _floor(day, M):
    """L11: the register, two faults from the floor, and the weaving step's instructions and photo checks."""
    from apps.core.models import to_date
    from apps.manufacturing.maintenance_requests import raise_request

    Party, Role = M("core.Party"), M("core.PartyRoleAssignment")
    lohia = Party.objects.create(code="V-LOHIA", name="Lohia Corp", legal_name="Lohia Corp Limited",
                                 email="service@lohia.example", default_currency=M("core.Currency").objects.get(code="INR"))
    Role.objects.create(party=lohia, role="vendor")
    M("core.Address").objects.create(party=lohia, line1="D-3/A Panki Industrial Area", city="Kanpur",
                                     state="Uttar Pradesh", postal_code="208022",
                                     country=M("core.Country").objects.get(code="IN"), is_primary=True)
    M("accounting.PartyTaxProfile").objects.create(party=lohia, gstin="")
    machine = {row.code: row for row in M("manufacturing.Machine").objects.filter(
        code__in=("EXT-1", "LOOM-03", "LOOM-05", "STITCH-1"))}
    Equipment = M("manufacturing.Equipment")
    Equipment.objects.create(code="EQ-LOOM-05", name="6-shuttle circular loom", machine=machine["LOOM-05"],
                             maker="Lohia", model_number="LSL 6/1000", serial_number="LS-4417", vendor=lohia,
                             bought_on=day(-400), installed_on=day(-390), warranty_until=day(19),
                             warranty_terms="Parts and labour, shuttles and wheels excluded")
    Equipment.objects.create(code="EQ-EXT-1", name="Tape line, 120 mm", machine=machine["EXT-1"],
                             maker="J P Extrusiontech", serial_number="JP-120-0098", bought_on=day(-900),
                             installed_on=day(-880), warranty_until=day(-60), warranty_terms="Screw and barrel")

    Employee, Station = M("hr.Employee"), M("manufacturing.LoomStation")
    lakshmi = Employee.objects.get(party__name="Lakshmi Rao")
    ganesh = Employee.objects.get(party__name="Ganesh More")
    raise_request(machine["LOOM-03"], lakshmi, "Warp let-off squealing at full speed",
                  station=Station.objects.get(code="LOOM-EXIT"))
    cutter = raise_request(machine["STITCH-1"], ganesh, "Hot cutter blade dull; mouths fraying", machine_stopped=True,
                           station=Station.objects.get(code="CONV-1"))
    cutter.take_up(to_date(cutter.raised_at), D("45"))

    weave = M("manufacturing.RoutingOperation").objects.get(routing__code="R-FAB", sequence=10)
    weave.instructions = ("Check the warp tension on the gauge before the first metre.\n"
                          "Stop at a broken end and tie it in; never weave over it.")
    weave.photo_checks = "First metre against the standard\nSelvedge, both edges"
    weave.save()
