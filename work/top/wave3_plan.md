# Wave 3 plan (written 25 Dec 2026, 10:20 UTC, while g135 and wave 2 run)

Base: wave 2's integrated tip (wave 3 depends on it: the portal approves wave 2's artworks, WhatsApp is a channel of
wave 2's notification centre, L20's table 6A sits on the GST returns wave 1 changed). Launch once wave 2 is merged
into one tree and its suite is green; gate wave 2 and build wave 3 at the same time (builders nice 19, parallel 1).

Four builders, owned files apart, each two halves -> review -> correct (same script shape as wave 2:
erp-wave2-build-wf_be423bbd-1f6.js).

## w3-gst (apps/gst/*, apps/accounting/tds.py + tcs.py + dated_rates.py, frontend/src/modules/gst/*)
1. GSP adapter, provider-neutral: one interface (generate IRN, cancel IRN, get IRN by document; generate e-way bill,
   cancel, extend, update vehicle) with a fake provider for tests and a settings-chosen real one; credentials from
   settings/env only; every request and response kept on the document (EInvoice.record exists: einvoice.py:149);
   idempotent (a retry after a timeout asks "get by document" before generating again: never two IRNs); a refused
   response kept with its error codes in words. The hand-upload path stays as the fallback.
2. GSTR-9 and 9C: the annual return compiled from the year's filed GSTR-1/3B records and the books (tables 4-19),
   amendments in the next year's returns up to the s.16(4)/s.37 cut-off (30 November) flagged; 9C: books turnover
   (from the annual accounts, wave 1) reconciled to the return with the differences listed. JSON for the portal.
3. Statutory due-date calendar: GSTR-1 (11th), GSTR-3B (20th), TDS/TCS deposit (7th; 30 April for March), 24Q/26Q/27Q
   (31 Jul/Oct/Jan/May), PF/ESI (15th), PT, advance tax instalments; each due shown with what is unfiled/unpaid;
   TDS interest worked on late deduction (1%/month) and late deposit (1.5%/month, s.201(1A)) and the s.234E fee,
   with a challan for it.
4. L14: TDS thresholds and GST rates as dated rows on the one DatedRate mechanism (accounting/dated_rates.py), the
   next budget a data entry; the thresholds the code holds as constants moved to data, with a migration.

## w3-acct (apps/accounting/* except tds/tcs, apps/assets/*, apps/hr/bank_file.py shared helper, frontend accounts, money)
1. Schedule II depreciation: check what assets/ does today (tax.py says the books keep straight line under Schedule
   II): useful lives per Schedule II Part C by category as dated data, 5% residual, extra shift depreciation (double
   shift +50%, triple +100% for the days so worked) for plant, component accounting, the change of estimate
   prospectively; the Companies Act fixed-asset schedule for the notes.
2. Vendor and customer balance confirmations: a run for a date that prints/emails each party its balance with the open
   documents, records the reply (agreed / differs by X with their list), and lists the differences to clear.
3. Payment bank file: vendor payments in the bank's bulk-upload format (NEFT/RTGS, beneficiary from the confirmed
   PartyBankAccount), sharing hr/bank_file.py's file and return handling (move the shared part to accounting or core;
   one owner), a returned payment reversing as a bounce does.

## w3-trade (apps/sales/*, apps/purchasing/*, frontend sales, purchasing)
1. L20 export papers: shipping bill number, date, port code on the export invoice and in GSTR-1 table 6A (coordinate:
   w3-gst owns gstr1 code; this builder adds the fields and the left note), packing list, certificate of origin,
   export proceeds tracked to realisation (eBRC, FEMA period 9 months, overdue list), IGST refund claim where exports go
   with payment.
2. L37: RoDTEP / duty drawback receivable booked on each shipping bill and cleared on credit of the scrip/amount;
   Advance Authorisation and EPCG licences with their export obligation tracked against the imports made under them
   (bill of entry, L21) and the exports that discharge them.
3. 26AS import: the TRACES 26AS text/CSV read and matched to sales/tds.py's TDS receivable (confirm exists: tds.py:60),
   unmatched both sides listed.

## w3-portal (apps/web portal views, apps/core notifications channels, frontend portal)
1. Customer portal: a customer's people sign in (their own accounts, second factor policy, rate limited), see only their
   party's orders, deliveries, invoices, statement and amount due, download PDFs, raise a complaint, approve or reject
   an artwork version (wave 2), and see their tender/sample status; every read scoped by party (audit shape 8) and
   tested as another customer's user getting 404.
2. WhatsApp channel, provider-neutral (Meta Cloud API shape): template messages for invoice sent, payment reminder,
   order confirmation, dispatch with e-way bill; opt-in kept per contact; each message kept on its document with its
   delivery status (webhook); a fake provider for tests; a channel of the notification centre, not a second one.

## Needs from the owner
- GSP choice and keys; WhatsApp Business provider and number. Without them both ship with only the fake provider.
