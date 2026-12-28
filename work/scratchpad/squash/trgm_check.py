import django, os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()
from django.apps import apps
pairs = [("accounting_payment","number"),("accounting_payment","reference"),("accounting_payment","memo"),
 ("accounting_journalentry","reference"),("accounting_journalentry","memo"),
 ("inventory_stockmovement","reference"),("inventory_lot","code"),("inventory_lot","supplier_reference"),
 ("purchasing_purchaseorder","number"),("purchasing_purchaseorder","reference"),("purchasing_bill","number"),
 ("purchasing_bill","reference"),("purchasing_goodsreceipt","number"),("purchasing_goodsreceipt","reference"),
 ("sales_invoice","number"),("sales_invoice","reference"),("sales_salesorder","number"),("sales_salesorder","reference"),
 ("sales_delivery","number"),("sales_delivery","reference"),("sales_quotation","number"),("sales_quotation","reference")]
by_table = {m._meta.db_table: m for m in apps.get_models()}
for t, c in pairs:
    m = by_table.get(t)
    cols = {f.column: f for f in m._meta.concrete_fields} if m else {}
    f = cols.get(c)
    name = f"{t}_{c}_trgm"[:63]
    print(t, c, "MODEL" if m else "NO-MODEL", type(f).__name__ if f else "NO-COLUMN", name, len(f"{t}_{c}_trgm"))
print(len(pairs))
