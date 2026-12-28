from apps.manufacturing import counters
from django.apps import apps
for m in apps.get_app_config("manufacturing").get_models():
    if "Counter" in m.__name__ or "Equipment" in m.__name__ or "Fault" in m.__name__ or "Maintenance" in m.__name__ and "Request" in m.__name__:
        print("==", m.__name__, [f.name for f in m._meta.fields][:25])
        for o in m.objects.all().order_by("pk")[:12]:
            print("  ", {f.name: getattr(o, f.attname) for f in m._meta.fields if f.name not in ("created_by","updated_by","updated_at")})
