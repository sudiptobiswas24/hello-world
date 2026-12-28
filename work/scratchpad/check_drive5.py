import datetime
from django.apps import apps
from apps.manufacturing.job_view import job_rows, open_jobs
for r in job_rows():
    print({k: r.get(k) for k in ("sales_order", "sales_order_number", "customer", "item", "work_order", "work_order_number", "quantity", "owed", "state", "expected", "promised", "late", "not_on_a_run", "uncovered")})
print("--- photos")
for name in ("PhotoCheck",):
    M = apps.get_model("manufacturing", name)
    for o in M.objects.all():
        print({f.name: getattr(o, f.attname) for f in M._meta.fields if f.name in ("id","work_order","step","check","voided_at","voided_reason","taken_by","operator","taken_at")})
WO = apps.get_model("manufacturing", "WorkOrder")
for w in WO.objects.filter(number__in=["WO-2026-00009","WO-2026-00010","WO-2026-00001"]):
    print(w.number, w.item.sku, w.status, w.quantity if hasattr(w,"quantity") else "", getattr(w, "sales_order_line_id", None))
