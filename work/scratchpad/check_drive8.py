from django.apps import apps
I = apps.get_model("inventory", "Item")
print([I.objects.get(pk=p).sku for p in (1,2,3,4)])
for name in ("BisLicence", "IsiMarking", "Inspection"):
    M = apps.get_model("quality", name)
    for o in M.objects.order_by("-pk")[:1]:
        print(name, {f.name: str(getattr(o, f.attname)) for f in M._meta.fields if f.name not in ("created_by","updated_by","created_at","updated_at")})
