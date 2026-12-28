from django.apps import apps
M = apps.get_model("quality", "BisTest")
for o in M.objects.all():
    print({f.name: str(getattr(o, f.attname)) for f in M._meta.fields if f.name not in ("created_by","updated_by","created_at","updated_at")})
L = apps.get_model("quality", "BisLicence")
print([f.name for f in L._meta.get_fields()])
C = apps.get_model("quality", "Characteristic")
print([(c.pk, c.code) for c in C.objects.all()])
