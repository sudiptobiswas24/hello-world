"""
The demo's fixed assets under Schedule II (w3-acct), called from load_demo by one line, after the fixed assets go
into service and before the books step closes the months before the story.

It finds what it needs by code, so load_demo passes only its today:

- Schedule II Part C's classes and lives, loaded unconfirmed (manage.py load_schedule_ii).
- PM-S2, plant and machinery on Schedule II straight line, Part C IV(i)(a): 15 years, 5% residual, extra shift.
- The second tape line, EXT-2, 48,00,000, bought on the day the books opened (so typed in, an opening balance)
  and put to use from the first of the next month, its screw and barrel split off as a component of 6,00,000
  over five years: the line is 42,00,000 less 2,10,000 over fifteen years, the screw 6,00,000 less 30,000 over five.
- The line worked double shift from the 20th of the month before last to the 10th of last month, a span across a
  month end, from the shift register; and both are charged through last month, the extra shift beside each month's
  normal charge.
"""

import datetime
from decimal import Decimal as D

from django.apps import apps
from django.utils import timezone

DAY = datetime.timedelta(days=1)


def load(today=None):
    from apps.assets.management.commands.load_schedule_ii import load as load_part_c

    M = apps.get_model
    today = today or timezone.localdate()
    load_part_c()
    books = M("accounting.BooksOpening").get()
    machinery = M("assets.AssetCategory").objects.get(code="PM")
    category = M("assets.AssetCategory").objects.create(
        code="PM-S2", name="Plant and machinery, Schedule II", asset_account=machinery.asset_account,
        accumulated_account=machinery.accumulated_account, expense_account=machinery.expense_account,
        disposal_account=machinery.disposal_account, default_life_months=180, method="schedule_ii_slm",
        life_class=M("assets.UsefulLifeClass").objects.get(code="PM-GEN"))
    # Part C's life from the day Schedule II came into force: left empty, it is Part C's 15 years.
    M("assets.CategoryLife").objects.create(category=category, applies_from=datetime.date(2014, 4, 1))

    line = M("assets.FixedAsset").objects.create(name="Tape line 2, 150 mm (EXT-2)", category=category,
                                                 acquisition_date=books.opened_on, cost=D("4800000"))
    screw = line.split_off("Screw and barrel (EXT-2)", "600000", 60)
    # From the first of the month after the books opened: the story's 1 July. The day after the opening is not always
    # that day, since moving the story keeps the opening's day of the month (30 June moved two months is 30 August).
    line.place_in_service(on_date=(books.opened_on.replace(day=1) + datetime.timedelta(days=32)).replace(day=1))

    last_month_end = today.replace(day=1) - DAY
    month_before_last = (last_month_end.replace(day=1) - DAY).replace(day=1)
    M("assets.ShiftWorking").objects.create(
        asset=line, from_date=month_before_last.replace(day=20), to_date=last_month_end.replace(day=10), shifts=2,
        note="Shift register, tape plant: B shift run on for the cement season")
    for asset in (line, screw):
        asset.refresh_from_db()
        asset.depreciate(through=last_month_end)
