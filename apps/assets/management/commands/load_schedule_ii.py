"""
Load Schedule II Part C's classes of asset and their useful lives (assets.schedule_ii), for the accountant.

Each life is a row from the day it applies: 1 April 2014, when Schedule II to the Companies Act, 2013 came
into force for financial years from then. The text could not be read at its official source from where this
was written (the Ministry's and the Income-tax department's sites did not answer): the lives, the numbering
and the NESD marks below are as the schedule is generally reproduced, and each row names that it is
unconfirmed. A life is only reference: what a category is charged at is its own dated life (Fixed assets >
Asset categories > Lives), which defaults to Part C's and departs from it only with a justification.
Running it again adds only what is missing and changes nothing already there.
"""

import datetime

from django.core.management.base import BaseCommand
from django.db import transaction

AUTHORITY = ("Companies Act 2013, Schedule II Part C, in force from 1 April 2014 "
             "(as generally reproduced; unconfirmed against the official text)")
IN_FORCE_FROM = datetime.date(2014, 4, 1)

# (code, where Part C lists it, name, years, extra shift): the classes this plant is likely to hold. Extra
# shift for plant and machinery only; Part C marks buildings, roads, furniture, electrical installations and
# continuous process plant NESD (no extra shift depreciation).
CLASSES = (
    ("BLD-RCC", "I(a)", "Buildings other than factory buildings, RCC frame structure", 60, False),
    ("BLD-OTH", "I(b)", "Buildings other than factory buildings, other than RCC frame structure", 30, False),
    ("BLD-FACT", "I(c)", "Factory buildings", 30, False),
    ("BLD-FENCE", "I(d)", "Fences, wells, tube wells", 5, False),
    ("BLD-TEMP", "I(e)", "Other buildings, including temporary structures", 3, False),
    ("ROAD-RCC", "III(a)", "Carpeted roads, RCC", 10, False),
    ("ROAD-OTH", "III(b)", "Carpeted roads, other than RCC", 5, False),
    ("ROAD-NC", "III(c)", "Non-carpeted roads", 3, False),
    ("PM-GEN", "IV(i)(a)", "Plant and machinery, other than continuous process plant (general rate)", 15, True),
    ("PM-CPP", "IV(i)(b)", "Continuous process plant for which no special rate is prescribed", 25, False),
    ("FURN", "V(i)", "Furniture and fittings, general", 10, False),
    ("VEH-2W", "VI(a)", "Motor cycles, scooters and other mopeds", 10, False),
    ("VEH-HIRE", "VI(b)", "Motor buses, lorries, cars and taxis used in a business of running them on hire", 6,
     False),
    ("VEH-OTH", "VI(c)", "Motor buses, lorries and cars other than those used in a business of running them on "
                         "hire", 8, False),
    ("VEH-HEAVY", "VI(d)", "Motor tractors, harvesting combines and heavy vehicles", 8, False),
    ("VEH-EV", "VI(e)", "Electrically operated vehicles, battery or fuel cell powered", 8, False),
    ("OFF-EQ", "XI", "Office equipment", 5, False),
    ("COMP-SRV", "XII(a)", "Servers and networks", 6, False),
    ("COMP-END", "XII(b)", "End user devices: desktops, laptops and the like", 3, False),
    ("LAB-GEN", "XIII(i)", "Laboratory equipment, general", 10, False),
    ("ELEC", "XIV", "Electrical installations and equipment", 10, False),
    ("HYDR", "XV", "Hydraulic works, pipelines and sluices", 15, False),
)


def load():
    from apps.assets.schedule_ii import UsefulLife, UsefulLifeClass

    added = 0
    with transaction.atomic():
        for code, part_c, name, years, extra_shift in CLASSES:
            life_class, _ = UsefulLifeClass.objects.get_or_create(
                code=code, defaults={"part_c": part_c, "name": name, "extra_shift": extra_shift})
            _, made = UsefulLife.objects.get_or_create(
                life_class=life_class, applies_from=IN_FORCE_FROM,
                defaults={"life_years": years, "authority": AUTHORITY})
            added += made
    return added


class Command(BaseCommand):
    help = "Load Schedule II Part C's classes of asset and their useful lives, unconfirmed, for the accountant."

    def handle(self, *args, **options):
        added = load()
        self.stdout.write(f"{added} useful life(s) added from Schedule II Part C, unconfirmed: the accountant checks "
                          "them under Fixed assets > Useful lives before a category is set to follow one.")
