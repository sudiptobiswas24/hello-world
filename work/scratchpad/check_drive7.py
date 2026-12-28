from django.apps import apps
B = apps.get_model("manufacturing", "BillOfMaterials")
b = B.objects.get(pk=11)
print(b, b.item.sku, b.version)
for l in b.components.all():
    print("  ", {f.name: str(getattr(l, f.attname)) for f in l._meta.fields if f.name not in ("created_by","updated_by","created_at","updated_at","id","bom")})
print([m.__name__ for m in apps.get_app_config("quality").get_models()])
