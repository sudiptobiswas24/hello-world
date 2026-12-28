import pathlib
p = pathlib.Path("apps/inventory/classification.py")
s = p.read_text()
old_doc = '''Consumption is what left stock as an issue (production, a department's issue, a delivery), net of what came
back as one, at the cost it left at: StockMovement rows of type issue, booked in the period, less the receipts
that give an issue back (came_back()). Transfers move stock between our own shelves and adjustments are losses,
not use: neither counts.
'''
new_doc = '''Consumption is what left stock as an issue (production, a department's issue, a delivery), net of what came
back as one, at the cost it left at: StockMovement rows of type issue, booked in the period, less the receipts
that give one of those issues back (came_back()). A return is a correction of its issue, so it nets against that
issue alone: in the issue's month, and only when the issue is the period's. A return of an issue booked before
the period takes nothing off the period's use (inv4 review: 10 bearings out in August and back in September read
-6 used in a September-November run), and a month never uses less than nothing. Transfers move stock between our
own shelves and adjustments are losses, not use: neither counts.
'''
assert old_doc in s
s = s.replace(old_doc, new_doc)
start = s.index("def came_back():")
end = s.index("class ClassificationRun(AuditModel):")
new_fns = '''def came_back(period_from, period_to):
    """
    The receipts that give back an issue booked in the period, as this module can know them: posted returns to
    stores booked in the period, each at the money its issue booked (StoreReturnLine.post), grouped by item and
    by the month of the issue they give back.
    """
    from .issues import StoreReturnLine

    return (StoreReturnLine.objects
            .filter(store_return__posted=True, movement__isnull=False,
                    movement__booked_on__gte=period_from, movement__booked_on__lte=period_to,
                    issue_line__movement__booked_on__gte=period_from, issue_line__movement__booked_on__lte=period_to)
            .values(item=models.F("movement__item"), year=models.F("issue_line__movement__booked_on__year"),
                    month=models.F("issue_line__movement__booked_on__month"))
            .annotate(quantity=Sum("movement__quantity"), value=Sum("movement__value")))


def consumption(period_from, period_to):
    """
    {item id: (quantity, value, [quantity per month])}: issues booked in the period, at cost, net of what came back
    against them in the period, each return in its issue's month (an issue's quantity is negative and a return's
    positive: one sum nets them).
    """
    months = month_starts(period_from, period_to)
    issued = (StockMovement.objects.filter(movement_type=MovementType.ISSUE,
                                           booked_on__gte=period_from, booked_on__lte=period_to)
              .values(item=models.F("item_id"), year=models.F("booked_on__year"), month=models.F("booked_on__month"))
              .annotate(quantity=Sum("quantity"), value=Sum("value")))
    used = {}
    for row in [*issued, *came_back(period_from, period_to)]:
        entry = used.setdefault(row["item"], {"quantity": Decimal("0"), "value": Decimal("0"),
                                              "months": {month: Decimal("0") for month in months}})
        month = next(start for start in months if (start.year, start.month) == (row["year"], row["month"]))
        entry["quantity"] -= row["quantity"]
        entry["value"] -= row["value"]
        entry["months"][month] -= row["quantity"]
    return {item: (entry["quantity"], entry["value"], list(entry["months"].values())) for item, entry in used.items()}


'''
s = s[:start] + new_fns + s[end:]
p.write_text(s)
