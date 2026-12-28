"""
w3-portal part 1: the customer portal. Every figure a test asserts, worked here by hand.

Fixture (apps.sales.tests_base.SalesTestCase): base currency, item WDG-1 at 4.00 cost, no tax on the lines,
terms 2/10 net 30, today far after March 2026 so every March invoice is overdue.

REFUSALS FIRST
 R1  B's person asks A's order / delivery / invoice / its PDF / complaint / artwork version / tender / sample
     -> 404, each (scoped by party: audit shape 8). The same for a draft order, an unposted delivery or invoice of
     B's own (never shown to a customer).
 R2  a portal person asks every routed office address (every URL pattern outside /api/portal/ that is not a
     sign-in page): /api/... -> 403; a page by GET -> 302 to /portal/; any other method -> 403.
 R3  an office person (Sales Manager, superuser) asks a customer's portal address -> 403: they are not a customer.
 R4  a portal person by HTTP basic (password alone) -> 401/403, never data; a portal login is never given a role.
 R5  a closed account: its open session ends (403 at the next call); the password no longer signs in.
 R6  complaint naming a batch never shipped to the customer -> 400 "No batch LOT-X was shipped to you." (the same
     words whether the batch exists or not: nothing about another customer's batches is told).
 R7  artwork: a draft, an older version, a decided one -> 400 in the model's own words; a rejection without a note
     -> 400 on "note".
 R8  office: making an account for a party that is not a customer -> 400; an email that is already a login -> 400;
     closing without a reason -> 400; closing a closed one -> 400; reopening an open one -> 400.
 R9  a Sales Rep (no portal rights) makes or closes an account -> 403.

HAPPY PATH (numbers)
"""
from decimal import Decimal as D

TWO = D("0.01")

# A: order 10 x 100.00, shipped in full, invoiced, 400.00 received and allocated.
a_order = (D("10") * D("100.00")).quantize(TWO)
a_invoice = a_order
a_receipt = D("400.00")
a_due = a_invoice - a_receipt
# B: order 5 x 100.00, invoiced, nothing paid.
b_order = (D("5") * D("100.00")).quantize(TWO)
b_due = b_order

print("A order total", a_order)          # 1000.00
print("A invoice total", a_invoice)      # 1000.00
print("A amount due", a_due)             # 600.00
print("A overdue (due 31 Mar 2026)", a_due)  # 600.00: invoice 1 Mar + net 30 = 31 Mar, long past
print("B amount due", b_due)             # 500.00

# A's statement: invoice debit 1000.00 (balance 1000.00), receipt credit 400.00 (balance 600.00).
running = D("0")
rows = [("Invoice", a_invoice, D("0")), ("Receipt", D("0"), a_receipt)]
for kind, debit, credit in rows:
    running += debit - credit
    print("A statement", kind, debit, credit, running)
assert running == a_due == D("600.00")

# Partial shipment shown to the customer: A's second order 8 x 50.00 = 400.00, 3 shipped -> 5 to come.
second = (D("8") * D("50.00")).quantize(TWO)
print("A second order total", second, "shipped 3, to come", D("8") - D("3"))  # 400.00, 5

# Artwork: v1 sent on the day, approved by "Ravi Kumar (portal)"; withdrawn -> sent again; rejected with a note.
print("decided_by", "Ravi Kumar (portal)")
