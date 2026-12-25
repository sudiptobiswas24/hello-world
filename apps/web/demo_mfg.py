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
    for where, on, shift, quantity, uom, note in (
            ("EXT", machine["EXT-1"], None, "3200", kg, "The 120 mm line at its rated draw, less a die change"),
            ("LOOM", None, None, "480", kg, "Any six-shuttle loom, a shift"),
            ("LOOM", machine["LOOM-05"], day_shift, "520", kg, "The 50 cm loom on days, with its best crew"),
            ("CONV", machine["STITCH-1"], None, "16000", nos, "A cut-and-stitch line, a shift")):
        Target.objects.create(work_centre=centre[where], machine=on, shift=shift, quantity=D(quantity), uom=uom,
                              valid_from=day(-30), note=note)
    Target.objects.create(work_centre=centre["LOOM"], quantity=D("500"), uom=kg, valid_from=day(7),
                          note="With the new shuttle wheels in")

    Tool, Renewal = M("manufacturing.Tool"), M("manufacturing.ToolRenewal")
    wrong = Renewal.objects.create(tool=Tool.objects.get(code="CYL-ATTA-1"), renewed_on=day(-20),
                                   reference="ENG/2026/118")
    wrong.void("Entered against colour 1; the engraver's note is for colour 2")
    Renewal.objects.create(tool=Tool.objects.get(code="CYL-ATTA-2"), renewed_on=day(-20), reference="ENG/2026/118",
                           notes="Chrome worn through on the sheaf; re-engraved and chromed")
