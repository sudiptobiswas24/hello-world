from django.apps import apps
P = apps.get_model("quality", "PlanLine")
for l in P.objects.filter(plan_id=3):
    print({f.name: str(getattr(l, f.attname)) for f in P._meta.fields if f.name not in ("created_by","updated_by","created_at","updated_at")})
R = apps.get_model("quality", "Reading")
print(R.objects.filter(inspection_id=7).count())
