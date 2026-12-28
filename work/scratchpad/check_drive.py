import datetime, json
from decimal import Decimal
from apps.manufacturing.targets import daily_against_target, stage_wastage
day = datetime.date(2026, 12, 26)
rows = daily_against_target(day)
for r in (rows if isinstance(rows, list) else rows.get("rows", rows)):
    print({k: r.get(k) for k in ("machine", "machine_code", "shift", "operator", "made", "target", "percent", "scrapped", "waste_percent", "norm_percent", "unit") if k in r} if isinstance(r, dict) else r)
print("---")
w = stage_wastage(datetime.date(2026, 12, 1), day)
for r in (w if isinstance(w, list) else w.get("rows", w)):
    print(r)
