import datetime
from apps.manufacturing.orders import ProductionEntry
print([f.name for f in ProductionEntry._meta.fields])
for e in ProductionEntry.objects.filter(posted=True, voided_at__isnull=True, entry_date__gte=datetime.date(2026,12,1)).select_related("work_order", "machine", "work_centre"):
    print(e.pk, e.entry_date, e.work_order.number, e.work_order.item.sku, e.quantity_good if hasattr(e, "quantity_good") else "", e.machine and e.machine.code, e.work_centre and e.work_centre.code, e.shift_id)
