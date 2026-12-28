import django
from django.apps import apps
from django.db.models.fields import NOT_PROVIDED
for m in apps.get_models():
    for f in m._meta.concrete_fields:
        if f.null and f.has_default():
            d = f.default
            if d is None: continue
            print(m._meta.label, f.name, repr(d)[:60])
