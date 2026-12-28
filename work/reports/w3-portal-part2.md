# w3-portal, part 2: WhatsApp, a channel of the notification centre

Worktree /home/user/work/w3-portal (built on ce0df551; part 1 is 6e7f1b67). Part 2 was built by a builder stopped by
a usage limit at 15:19 UTC on 26 December with everything uncommitted and no report; this sitting read its edits,
finished them and committed them as one commit: 600521c1 (detached HEAD in the worktree, not pushed). Scenario table: /home/user/work/calc_w3-portal/whatsapp_scenarios.py
(W1-W16 refusals, H1-H10 figures, N1-N3 the failure told).

## What was built

### Templates (apps/core/whatsapp.py WhatsAppTemplate; Settings > System > WhatsApp templates)

WhatsApp lets a business start a conversation only with a template its provider approved. A template is kept as
approved: name (Meta's form: a-z, 0-9, _), language code (en, en_US, hi), body of at most 1,024 characters with
places {{1}} to {{n}}, none missing, and what it is for in the plant's words. Once a message has been sent with it,
its name, language and body are kept: it is switched off (and a new one made), never changed or deleted. A template
a rule sends cannot be deleted either.

### Opt-in (WhatsAppOptIn; Sales > Customers > WhatsApp opt-ins)

Per contact: the number they agreed on (normalised to the country's code and number, E.164 digits; a ten-digit
mobile with no code is taken as India's), the day, how (signed form, wrote to us, call, mail, in person) and where
the proof is, and who recorded it. One standing opt-in a contact (partial unique constraint, the contact row held
while it is asked). Never edited or deleted: withdrawn (how, on a day by correction_date: not before it was given,
not a day to come, and a note), and a new one recorded if they agree again. A contact who writes STOP (or
UNSUBSCRIBE) on WhatsApp is withdrawn by the webhook from the day the provider stamps; a replayed STOP, or one dated
before a later opt-in, withdraws nothing.

### Messages (WhatsAppMessage, WhatsAppReceipt; Sales > Customers > WhatsApp messages, and on every record)

Sent as an action of wave 2's rules engine: a rule (Settings > Rules) with "Then: Send a WhatsApp message" names the
template, whose people are written to (a field of the record naming a party, up to three steps: customer,
invoice__customer) and what fills each place, in order (a field, a field up to three steps away, or a figure the
module registers: an invoice's total, amount due and e-way bill, an order's total, a delivery's e-way bill;
apps/portal/told.py). The rule is refused, beside its box, when the template is missing or off, the party path names
no party, the fillers do not match the places in number, a filler is neither a field nor a figure, or whoever sets
it up may not read a kind it reads from. The rule runs after the event's transaction commits: a change rolled back
writes to nobody, and no row is held while the provider answers.

Each message is kept on its record: the template, rule, opt-in, contact, number, the record as named then, what
filled each place and the filled body (facts, never worked out again), status (queued, sending, accepted by the
provider, sent, delivered, read, failed with the provider's words) and the moment of each. Nothing is sent to a
contact without a standing opt-in (checked holding the opt-in row, and again in save()). What happened is on the
rule's runs ("Sent Invoice sent to Acme. Sanjay Patil on 919876543210: accepted by the provider", or "Not sent:
nobody at Acme has agreed").

The provider's webhook (/api/core/whatsapp/webhook/): GET is the subscription handshake, answered only for the
verify token in the settings; POST is taken only with X-Hub-Signature-256, the app secret's HMAC-SHA256 of the raw
body (403 otherwise, and 403 while no secret is set). Each receipt is kept once (unique provider, id, status): a
replay answers "replayed" and changes nothing; a status never moves back ("sent" after "delivered" keeps its moment
and is "stale"). A receipt heard before the provider's answer was kept is applied once it is.

A failed message is listed (the list's Failed facet) and can be sent again once, by whoever holds
core.resend_whatsappmessage: the same words to the same number, under the same opt-in, which must still stand, with
the template still on. The second try names the first (resend_of, one-to-one: the database refuses a second), and
is made holding the first's row, so two clicks at once give one resend. A second try that fails is never sent a
third time. Each failure is told through the notification centre (apps/core/notifications.py notify, key
"whatsapp-failed") to whoever may send it again, with how many wait; the unread one is brought up to date rather
than doubled.

### Providers (credentials from settings only)

Provider-neutral in the shape of Meta's WhatsApp Cloud API: settings.WHATSAPP_PROVIDER names "meta" (MetaCloud: POST
graph.facebook.com/{version}/{phone number id}/messages with a template message, bearer WHATSAPP_TOKEN) or "fake"
(Fake: the same payload into an outbox, refusals on demand; accepted only under tests or DEBUG). WHATSAPP_TOKEN,
WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_APP_SECRET, WHATSAPP_VERIFY_TOKEN, WHATSAPP_API_BASE and WHATSAPP_API_VERSION come
from the settings, never a screen. Not set up, a message is kept as failed, saying so: never as sent.

### Who (setup_roles)

| Role | May |
|---|---|
| Controller | keep templates (add, change, delete, view), set up rules (already), read messages |
| Sales Manager, AR Manager | record opt-ins and their withdrawal, read templates and messages, send a failed one again |
| Everyone else (Sales Rep included) | none of it: 403 from every address, no menu entry |

### Demo (apps/web/demo_w3portal.py)

The four templates (invoice sent, order confirmed, payment reminder, dispatched with its e-way bill and vehicle), a
rule for each (switched off: the demo has no provider) and Narmada's buyer Sanjay Patil's opt-in on a signed form.

## How to use it

1. Get the templates approved at the provider, then enter each as approved: Settings > WhatsApp templates > New.
2. Settings > Rules > New: what it watches (Invoice, Is posted), Then: Send a WhatsApp message, the template, To the
   people of: Customer, Fills its places with: number, total, due_date. Switch it on.
3. Record each contact's agreement: Sales > Customers > WhatsApp opt-ins > New. Withdraw it the day they say stop.
4. Messages appear on the record they are about (WhatsApp messages panel) and in Sales > Customers > WhatsApp
   messages. A failed one: open it, read why, Send again (once).
5. Server: set WHATSAPP_PROVIDER=meta and its keys in the settings (see What is left), and point the provider's
   webhook at /api/core/whatsapp/webhook/ with the verify token.

## Tests

All run as `PYTHONPATH=scripts/gate nice -n 19 .venv/bin/python manage.py test <labels> --settings=fastsettings
--exclude-tag migration --parallel 1`, with no GATE_RUNNING file present (outputs in /home/user/work/calc_w3-portal/).

| What | Result |
|---|---|
| apps.core.tests_whatsapp (29) + apps.portal (29, incl. tests_told's 2), final code | OK (t_wa5.txt) |
| apps.core + apps.portal together (975) | 3 failures (t_core2.txt): the two that already fail at ce0df551 (tests_permissions expects BillSerializer.read_back_lists == ["carried"]; tests_plant_name finds the demo company in apps/web/demo_sal.py), and the portal scoping test of part 1, which failed only because core's route walker ran first. That one is fixed (below) and proven both ways. |
| apps.web.tests + apps.web.tests_load_demo (84) | OK (t_web3.txt) |
| apps.web.tests_browser_whatsapp, Chromium | OK in 40 s, and OK at GATE_BROWSER_SLOWDOWN=4 (142 s) |
| apps.web.tests_browser_plat2 (the Rules screen) + tests_browser_portal (15) | OK |
| audit_invariants | No invariant findings (audit3.txt; rerun on the final code: audit4.txt) |
| makemigrations --check | No changes detected (0062_whatsapp read from mm_whatsapp.txt: Rule's three fields and action's choices, the four models, their constraints and indexes, each on the model meant) |
| npm run build, tsc -b, vitest (170) | OK |
| scripts/gate/screenkeys.py | 847 writes checked, 0 refused, unread or stale (was 842: template, opt-in, withdraw, resend, rule) |

What the tests prove, refusals first (calc: whatsapp_scenarios.py):
- W1-W4: a rule with no template, a party path naming no party (currency), 2 fillers for 3 places, a filler that is
  no field ("colour") are each refused beside their box; a rule naming what its maker may not read is refused.
- W5-W6: a body with {{1}} and {{3}} only, a name "Invoice Sent", a language "english" are refused. A template once
  sent refuses a changed body and a delete, and is switched off.
- W7-W9: a number of 5 digits, an opt-in given tomorrow, a second standing opt-in ("Sanjay Patil already agreed, on
  919876543210 on 01 Mar 2026: withdraw that first."), an inactive contact; an edit and a delete; a withdrawal dated
  before the opt-in and a second withdrawal, are refused. Through the API: 403/405 to PATCH and DELETE, STOP refused
  as a way a person records a withdrawal.
- W10-W11: nobody agreed, or their word withdrawn: no message, the rule's run says "Not sent: nobody at Acme has
  agreed to WhatsApp messages." H6: an event rolled back writes to nobody and keeps no run.
- W12: a wrong signature, no signature, no app secret: 403 and nothing changes. The handshake answers only the
  verify token. A receipt with no id, or a body out of shape, changes nothing (it matched a failed message kept with
  no id before the guard: `{'stale': 1} != {}`).
- W13 and H3: sent, delivered, delivered again (replayed), read, sent again (replayed): read, delivered at 1 April
  2026 08:00 UTC; "sent" heard after "delivered" keeps its moment (07:59) and moves nothing back. A receipt heard
  before the provider's answer is applied once it is.
- W14 and H4: a delivered message is not sent again; a failed one is, once (201, wamid.fake.2, same number and
  words); the second ask answers 400 "a failed message is sent again once, never twice"; the second try failing is
  refused "not sent a third time"; 2 messages, 2 sends. Withdrawn opt-in, or a Sales Rep: refused.
- W15: no provider set up: kept failed with its words, never as sent; set up since, sent again once.
- W16: a Sales Rep gets 403 from messages, resend, opt-ins and templates.
- H1: invoice posted, 10 x 100.00: parameters [number, "1,000.00", "01 Apr 2026"] (2 March + 30 days), Meta's payload
  exact, Meena (no opt-in) not written to. Order confirmed: [number, "1,000.00"]. H9 payment reminder with the
  morning's dunning notice on 15 April: [number, "1,000.00", "14"]. H10 dispatched: nothing when the e-way bill is
  prepared; on its number: [number, "123456789012", "KA25AB1234"]; the invoice's total and amount due 1,48,090.00
  and its e-way bill "-" until generated.
- N1-N3: a refusal at sending tells the Sales Manager and the AR Manager (not the Sales Rep) "A WhatsApp message
  failed: Invoice sent to Sanjay Patil (...). Failed and not sent again: 1.", linked to the message; a second failure
  by the webhook brings the same unread notification to 2; one sent again leaves one waiting.
- In the browser: the Controller makes the template and the rule on screen; the AR Manager records the opt-in from
  the contact picker, posts the invoice from its screen and reads on it "Invoice sent", 919876543210, "Accepted by
  the provider"; after the provider's failure, finds it under Failed with "(131026) Message undeliverable", sends it
  again, is taken to the new message, and the old one shows "Sent again as #n" and no button; withdraws the opt-in
  with what the buyer said. A Sales Rep is offered neither screen. The Controller switches the sent template off;
  its body is unchanged.

Fixed on the way (part 1's test, my file): apps/portal/tests.py counted HEAD among the detail routes' methods once
any earlier test in the same process had asked a route by GET, because DRF's view adds 'head' to the route's own
actions dict on its first GET. Run after core's route walker (test_p07) it asked 28, not 16. HEAD is left out now;
walker-then-portal passes with the change and fails without it (t_order_fixed.txt, t_order_unfixed.txt).

Not done: the flows were not driven live on a demo plant loaded with load_demo (the machine was shared with four
builders at a load of 15-17); the demo's WhatsApp data is read through the API as the demo's people in
tests_load_demo, and every flow is driven in the browser on fixtures. No document or file is produced by this work
other than the provider's payload, which a test reads back exactly. The migration has no data step, so there is no
MigrationExecutor test.

## What is left

Outside my files:
- settings | config/settings.py | the provider and its keys are read from the settings, which do not name them yet.
  Add, after SCHEDULER_RUNS:
  `WHATSAPP_PROVIDER = os.environ.get("WHATSAPP_PROVIDER", "")`, `WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")`,
  `WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")`,
  `WHATSAPP_APP_SECRET = os.environ.get("WHATSAPP_APP_SECRET", "")`,
  `WHATSAPP_VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")` (WHATSAPP_API_VERSION defaults to v21.0).
- O854 (broker role) is still open, as part 1 left it: its change spans files not mine (part 1's report has it exactly).

Defects seen and not fixed:
- minor | apps/core/whatsapp.py deliver | a message whose server stopped between taking it to "sending" and the
  provider's answer stays "sending" for good: not listed as failed, not sendable again, and nobody told. A sweep on
  the nightly schedule should mark one over an hour old failed, "not known to be sent: check with the contact before
  sending again", and the same for one left queued by a callback that never ran.
- minor | apps/core/rules.py _whatsapp_later | messages are handed to the provider in the request whose event set
  them off, after it commits: up to 10 s a contact if the provider hangs. A queue worker would take it out of the
  request.
- minor | apps/core/whatsapp.py tell_of_a_failure | the count told is of every party's failed messages, while the
  list a scoped reader opens shows only their parties'.
- minor | apps/core/whatsapp.py hear_inbound | only a text STOP is heard; Meta's opt-out button (an interactive or
  button reply) and every other reply are passed over, not kept on any record (replies on the record wait on the
  same inbound hook as L6's mail).
- statutory | apps/core/whatsapp.py WhatsAppOptIn | the opt-in keeps when, how and where the proof is; whether one
  taken on a call and recorded by staff is consent under the DPDP Act 2023 s.6 (free, specific, informed, a clear
  affirmative action) with the s.5 notice given, and how long the messages and opt-ins may be kept, is a question for
  the legal adviser.
