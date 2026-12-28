from apps.manufacturing.models import MaintenanceRequest
r = MaintenanceRequest.objects.get(pk=1)
j = r.job
print(type(j).__name__, {f.name: getattr(j, f.attname) for f in j._meta.fields if f.name not in ("created_by","updated_by")})
print(getattr(r, "status", None))
from apps.manufacturing.views import *
