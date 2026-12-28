from apps.manufacturing.job_view import job_rows
for r in job_rows():
    print({k: (str(v) if v is not None else None) for k, v in r.items() if not isinstance(v, (list, dict))})
from django.apps import apps
P = apps.get_model("manufacturing", "PhotoCheck")
print([f.name for f in P._meta.fields])
for o in P.objects.all():
    print({f.name: str(getattr(o, f.attname)) for f in P._meta.fields if f.name not in ("created_by","updated_by","created_at","updated_at","photo")})
