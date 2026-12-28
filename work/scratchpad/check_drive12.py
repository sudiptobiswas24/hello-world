import datetime
from django.apps import apps
W = apps.get_model("manufacturing", "WorkOrder")
print([(w.pk, w.number) for w in W.objects.filter(pk__in=[7, 8])])
w1 = W.objects.get(number="WO-2026-00001"); print(w1.quantity_produced if hasattr(w1, "quantity_produced") else [f.name for f in W._meta.fields if "quant" in f.name])
from apps.manufacturing.targets import daily_against_target
for r in daily_against_target(datetime.date(2026, 12, 26)):
    if r["machine"] == "LOOM-05" and r["shift"] == "A":
        print({k: str(v) for k, v in r.items() if not isinstance(v, (list, dict))})
