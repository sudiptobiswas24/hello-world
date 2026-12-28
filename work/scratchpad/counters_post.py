from datetime import timedelta
from django.utils import timezone
from apps.manufacturing import counters
now = timezone.now()
a = counters.post_reading("LOOM-05", "picks", "1200000", key="demo-l05-1", taken_at=now - timedelta(minutes=20))
b = counters.post_reading("LOOM-05", "picks", "1290000", key="demo-l05-2", taken_at=now - timedelta(minutes=1))
for r in (a, b):
    print(r.pk, r, r.moved, r.work_order, r.picks_per_inch, r.grams_per_metre, r.metres, r.kg, repr(r.no_run))
c = counters.post_reading("EXT-1", "kg", "50000", key="demo-ext1-1", taken_at=now - timedelta(minutes=15))
d = counters.post_reading("EXT-1", "kg", "50240.5", key="demo-ext1-2", taken_at=now - timedelta(minutes=2))
for r in (c, d):
    print(r.pk, r, r.moved, r.work_order, r.kg, repr(r.no_run))
