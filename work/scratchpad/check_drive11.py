from django.apps import apps
L = apps.get_model("quality", "BisLicence").objects.get(pk=1)
print([i.sku for i in L.items.all()])
R = apps.get_model("manufacturing", "MaintenanceRequest").objects.get(pk=3)
print(R.station, R.machine.code, R.raised_by.party.name)
R1 = apps.get_model("manufacturing", "MaintenanceRequest").objects.get(pk=1)
print(R1.machine.code, R1.state())
