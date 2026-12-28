"""w3-portal review fixes: every case and its expected figure, refusals first (plain Python, no Django)."""
from decimal import Decimal as D

print("F1 portal order papers (as SalesOrder.email_to_customer refuses them)")
for status, kind, untaxed, expect in [
    ("cancelled", "acknowledgement", False, "refused: This order is cancelled; nothing of it is sent."),
    ("cancelled", "proforma", False, "refused: This order is cancelled; nothing of it is sent."),
    ("confirmed", "proforma", True, "refused: a line naming no tax on a taxed item"),
    ("confirmed", "acknowledgement", False, "200 PDF"),
    ("confirmed", "proforma", False, "200 PDF"),
]:
    print(f"  {status:9} {kind:15} untaxed={untaxed!s:5} -> {expect}")
print("  papers offered: cancelled -> [] ; confirmed -> ['acknowledgement', 'proforma']")

print("F2 customer billed in USD (part-1 fixture) and EUR: 2 x 50.00 EUR at 1.10")
eur_total = 2 * D("50.00")
print("  EUR invoice total", eur_total, "EUR; base value", (eur_total * D("1.10")).quantize(D("0.01")))
print("  summary/: 200, overdue one line per currency (USD first by code order after base)")
print("  statement/?currency=EUR: closing", eur_total, "; statement/ with no currency: first currency, others offered")
print("  statement/?currency=GBP: 400 'Your account has nothing in GBP; it is in EUR, USD.'")

print("F3 export of /api/sales/invoices/?posted=true, rows 300.00 and 1000.00")
rows = [D("300.00"), D("1000.00")]
print("  foot 99999999.00 -> 400 (column sum is", sum(rows), ")")
print("  foot", sum(rows), "-> 200")
print("  Total column holding ids [2, 1] with key 'total' -> 400 (row 1: 2 is not its total 300.00)")
print("  a typed cell in a column naming no key -> 400")

print("F4 resend after the contact left: refused, outbox stays 0 (first try was refused by provider)")
print("  may_resend false for the same message; true while contact active, opt-in standing, template on")

print("F5 template invoice_sent 3 places, rule fills 3; body given ' Ref {{4}}.' -> 4 places")
print("  save refused while a rule sends it; same count of places (3) still saves")
print("  a mismatch reaching a run anyway -> RuleRun(done=False, 'Not sent: ... 4 places ... 3') kept")

print("F6 maker loses sales.view_salesorder; params read sales_order__reference")
print("  run refused, words name 'sales orders'; WhatsAppMessage count 0")

print("F7 anita (sales.view_invoice) leaves: rule still told 1 in AR Manager; a to-do for each rule keeper")
print("  anita loses sales.view_invoice (still active): run refused, and the keepers get a to-do too")

print("F8 WHATSAPP_PROVIDER/TOKEN/PHONE_NUMBER_ID/APP_SECRET/VERIFY_TOKEN read from the environment; unset -> ''")

print("F1/F2 in the browser (tests_browser_portal), base currency USD")
usd_due = D("1000.00") - D("400.00")
eur_invoice = 2 * D("50.00")
eur_in_base = (eur_invoice * D("1.10")).quantize(D("0.01"))
print("  amount due (base, each invoice at its own rate):", usd_due + eur_in_base)
print("  Overdue in USD tile:", usd_due, "; Overdue in EUR tile:", eur_invoice)
print("  statement ?currency=EUR closing:", eur_invoice, "; Currency select USD closing:", usd_due)
print("  cancelled order of 4 x 100.00 total USD", 4 * D("100.00"), ": no PDF links; confirmed order: both")
