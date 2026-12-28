"""
Part 2, the WhatsApp channel: every case and its expected figure, worked here in plain Python, refusals first.
Run: python3 whatsapp_scenarios.py
"""
import datetime
import hashlib
import hmac
import json
from decimal import Decimal

print("== Refusals ==")
refusals = [
    ("W1", "rule: action whatsapp, no template", "whatsapp_template", "Choose the template to send."),
    ("W2", "rule: whatsapp_to=currency (not a party)", "whatsapp_to", "names no party"),
    ("W3", "rule: template fills 3 places, 2 given", "whatsapp_params", "fills 3 places"),
    ("W4", "rule: a filler that is no field or figure", "whatsapp_params", "not a field"),
    ("W5", "template body {{1}} {{3}}: places not 1..n", "body", "{{1}} to {{n}}"),
    ("W6", "template name 'Invoice Sent' (Meta: a-z 0-9 _)", "name", "lower-case"),
    ("W7a", "agreement number '12345' (5 digits)", "number", "8 to 15 digits"),
    ("W7b", "agreement given on a day to come", "given_on", "has not come"),
    ("W7c", "second standing agreement for one contact", "contact", "already agreed"),
    ("W7d", "agreement for an inactive contact", "contact", "no longer"),
    ("W8a", "agreement edited after it was recorded", "-", "withdraw it and record another"),
    ("W8b", "agreement deleted", "-", "kept"),
    ("W9a", "withdrawal dated before the agreement was given", "-", "correction_date"),
    ("W9b", "withdrawal of a withdrawn agreement", "-", "already withdrawn"),
    ("W10", "record posted, no contact agreed", "rule run", "Not sent: nobody at Acme has agreed"),
    ("W11", "contact's agreement withdrawn", "rule run", "Not sent"),
    ("W12a", "webhook with a wrong signature", "403", "nothing changes"),
    ("W12b", "webhook while no app secret is set", "403", "nothing changes"),
    ("W13a", "the same 'delivered' twice", "replayed 1", "status stays"),
    ("W13b", "'sent' after 'read'", "stale 1", "stays read"),
    ("W14a", "resend of a delivered message", "400", "only a failed one"),
    ("W14b", "second resend of one failed message", "400", "sent again already"),
    ("W14c", "resend of a resend that failed", "400", "not a third time"),
    ("W14d", "resend after the agreement was withdrawn", "400", "withdrawn"),
    ("W15", "provider not set up", "failed", "not set up"),
    ("W16", "Sales Rep reads messages / resends / records agreement", "403", "role"),
]
for row in refusals:
    print(" | ".join(row))


def grouped(value, places=2):
    text = f"{abs(Decimal(value)):.{places}f}"
    whole, _, fraction = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        if head:
            pairs.insert(0, head)
        whole = ",".join(pairs + [tail])
    return ("-" if Decimal(value) < 0 else "") + whole + ("." + fraction if fraction else "")


print("\n== Figures a message carries ==")
quantity, price = Decimal("10"), Decimal("100")
total = quantity * price  # no tax on the fixture's lines
print("H1 invoice total", grouped(total))  # 1,000.00
invoice_date = datetime.date(2026, 3, 2)
due = invoice_date + datetime.timedelta(days=30)  # 2/10 net 30
print("H1 due date", due.strftime("%d %b %Y"))  # 01 Apr 2026
print("H1 lakhs", grouped(Decimal("1234567.50")))  # 12,34,567.50
body = "Dear customer, invoice {{1}} for Rs {{2}} is due on {{3}}."
params = ["INV-1", grouped(total), due.strftime("%d %b %Y")]
said = body
for n, value in enumerate(params, start=1):
    said = said.replace("{{%d}}" % n, value)
print("H1 body", said)

print("\n== Numbers as WhatsApp takes them (E.164 digits, no +) ==")


def normal(number):
    digits = "".join(ch for ch in number if ch.isdigit())
    if number.strip().startswith("00"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        digits = "91" + digits
    return digits if 8 <= len(digits) <= 15 else None


for given in ["+91 98765 43210", "98765-43210", "098765 43210", "0091 98765 43210", "+44 20 7946 0958", "12345"]:
    print(repr(given), "->", normal(given))

print("\n== Webhook ==")
secret = b"app-secret"
payload = {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
    "messaging_product": "whatsapp", "statuses": [{"id": "wamid.A", "status": "delivered", "timestamp": "1775030400",
                                                   "recipient_id": "919876543210"}]}}]}]}
raw = json.dumps(payload).encode()
print("signature header", "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()[:16] + "...")
moment = datetime.datetime.fromtimestamp(1775030400, tz=datetime.timezone.utc)
print("1775030400 is", moment.isoformat(), "=", (moment + datetime.timedelta(hours=5, minutes=30)).isoformat(), "IST")
RANK = {"queued": 0, "sending": 1, "accepted": 2, "sent": 3, "delivered": 4, "read": 5}
state = "accepted"
applied = replayed = stale = 0
heard = set()
for status in ["sent", "delivered", "delivered", "read", "sent"]:
    if status in heard:
        replayed += 1
        continue
    heard.add(status)
    if RANK[status] > RANK[state]:
        state, applied = status, applied + 1
    else:
        stale += 1
print("H3 final", state, "applied", applied, "replayed", replayed, "stale", stale)  # read 3 1 1

print("\n== Resend, once ==")
messages = [{"id": 1, "status": "failed", "resend_of": None}]


def resend(message):
    if message["status"] != "failed":
        return "refused: only a failed one"
    if message["resend_of"] is not None:
        return "refused: not a third time"
    if any(m["resend_of"] == message["id"] for m in messages):
        return "refused: sent again already"
    messages.append({"id": len(messages) + 1, "status": "accepted", "resend_of": message["id"]})
    return "sent again"


print("first", resend(messages[0]), len(messages))  # sent again 2
print("second", resend(messages[0]), len(messages))  # refused 2
messages[1]["status"] = "failed"
print("of the resend", resend(messages[1]), len(messages))  # refused: not a third time 2

print("\n== Payment reminder (DunningNotice made) ==")
as_of = datetime.date(2026, 4, 15)
days = (as_of - due).days
print("H9 days overdue", days, "amount", grouped(total))  # 14, 1,000.00

print("\n== STOP from the contact ==")
given_on = datetime.date(2026, 3, 1)
stop_at = datetime.datetime(2026, 3, 20, 4, 0, tzinfo=datetime.timezone.utc)
print("H5 withdrawn on", (stop_at + datetime.timedelta(hours=5, minutes=30)).date())  # 2026-03-20
regiven = datetime.date(2026, 3, 25)
print("H5 replayed STOP of 20 Mar after a new agreement of", regiven, "-> ignored:",
      (stop_at + datetime.timedelta(hours=5, minutes=30)).date() < regiven)

print("\n== Part 2, second sitting: a failure told, and dispatched with its e-way bill ==")
# N1: the provider refuses the first invoice's message -> kept failed; whoever may send it again (Sales Manager,
# AR Manager) is told; the Sales Rep is not. N2: a second message fails by the webhook -> the same unread
# notification brought up to date, the count 2.
waiting = 0
for how in ["refused at sending", "failed by the webhook"]:
    waiting += 1
    print("N", how, "-> Failed and not sent again:", waiting)
# A resend of the first takes it off the count: it is no longer waiting.
print("N3 after the first is sent again, waiting:", waiting - 1)

# H10 dispatched: gst's s1 invoice (1,000 sacks at 125 less 2%, IGST 18%; freight 3,000 at 18%), lorry KA25AB1234.
taxable = Decimal("1000") * Decimal("125") * (1 - Decimal("0.02"))
igst = (taxable * Decimal("0.18")).quantize(Decimal("0.01"))
freight = Decimal("3000") + (Decimal("3000") * Decimal("0.18")).quantize(Decimal("0.01"))
total = taxable + igst + freight
print("H10 taxable", taxable, "igst", igst, "freight with tax", freight, "total", grouped(total))  # 1,48,090.00
print("H10 message: invoice <number>, e-way bill 123456789012, vehicle KA25AB1234; amount due", grouped(total))
