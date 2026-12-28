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


def load_money(today=None):
    """
    Balance confirmations and a vendor bank file (w3-acct, part 2), once the books' last postings are in:

    - Vendor balances confirmed as at the end of last month: a letter to every vendor with a balance. Granule House
      replies that it differs, by its invoice GH/2291 for 11,800.00 not yet with us; the next vendor agrees.
    - The HDFC current account's number at the bank, and a NEFT file of today paying Granule House 1,18,000.00 and
      Western Masterbatch 35,400.00 to their confirmed accounts: written, not yet sent, for the accountant to upload.
    """
    M = apps.get_model
    today = today or timezone.localdate()
    anita = M("auth.User").objects.filter(username="anita").first()
    audit = {"created_by": anita, "updated_by": anita}
    run = M("accounting.BalanceConfirmationRun").objects.create(
        as_at=today.replace(day=1) - DAY, side="payable", note="For the half-year review by the statutory auditors.",
        **audit)
    letters = run.add_every_party(**audit)
    granule = next((letter for letter in letters if letter.party.code == "V-GRAN"), None)
    if granule is not None:
        granule.record_reply(agreed=False, replied_on=today, their_balance=granule.balance + D("11800.00"),
                             note="Our statement attached; GH/2291 is outstanding.")
        M("accounting.ReplyItem").objects.create(confirmation=granule, reference="GH/2291", date=run.as_at,
                                                 amount=D("11800.00"),
                                                 description="100 kg copolymer, delivered on the last day", **audit)
    agreeing = next((letter for letter in letters if letter.party.code != "V-GRAN"), None)
    if agreeing is not None:
        agreeing.record_reply(agreed=True, replied_on=today)

    bank = M("accounting.Account").objects.get(code="1010")
    bank.number_at_bank = "50200012345678"
    bank.save()
    payable = M("accounting.Account").objects.get(code="2000")
    drafts = [M("accounting.Payment").objects.create(
        party=M("core.Party").objects.get(code=code), direction="disbursement", payment_date=today,
        amount=D(amount), bank_account=bank, counterpart_account=payable, instrument="transfer", memo=memo, **audit)
        for code, amount, memo in (("V-GRAN", "118000.00", "Granule for the month"),
                                   ("V-WMB", "35400.00", "White masterbatch"))]
    M("accounting.VendorTransferFile").prepare(drafts, bank_account=bank, mode="neft", value_date=today, **audit)
