from datetime import timedelta
from django.utils import timezone
from django.core.exceptions import ValidationError
from apps.manufacturing.machines import Machine
from apps.manufacturing.station import run_on
from apps.manufacturing import counters
for m in Machine.objects.filter(code__startswith="LOOM").order_by("code")[:8]:
    try:
        r = run_on(m)
        print(m.code, "->", r.number, r.item.sku, r.released_at)
    except ValidationError as e:
        print(m.code, "refused", e.messages)
for m in Machine.objects.filter(code__startswith="EXT").order_by("code"):
    try:
        r = run_on(m)
        print(m.code, "->", r.number, r.item.sku, r.released_at)
    except ValidationError as e:
        print(m.code, "refused", e.messages)
