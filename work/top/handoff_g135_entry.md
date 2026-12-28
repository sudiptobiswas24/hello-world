**g135 is pushed (TIP, DATE), all six lanes green on one tip (gated as GATED), with the squash of 2026.** Waves
1, 2 and 3 of the depth build and the migration squash, 328 commits on d5f9b1e4. Each area was built by its own
builder in halves, each half reviewed adversarially and corrected; the three waves were then integrated, made green,
squashed, and reviewed again (integration, squash, fixes) before one gate ran on the result. The tag
`pre-squash-2026` (420a39c7) was pushed before the branch.
- Wave 1. GST: input credit ledger (CreditClaim); O534 3B credit held until GSTR-2B shows it; O726 import IGST in
  4(A)(1); O727 nothing posts into a filed month, "post late" into the current one; O728 exact GSTR-1 amounts; Rule
  37, s.17(5) and s.16(4) reversals; the monthly set-off (s.49, Rule 88A, PMT-06, s.50 interest, s.47 fee); O535 the
  GSTR-1 schema check. Accounts: Schedule III statements with last year, cash flow, day book; O729 disposal proceeds;
  auto-reversing accruals, prepaid schedules, close checks; post-dated cheques; nightly MRP, reminders and
  statements; bank rules. Stores: O735 indents and issues to a cost centre; O732 whole-warehouse count with freeze;
  O730 out for repair and quarantine; O731 close short; returnable packaging; ABC/XYZ and cycle counts. HR: O719
  leave setup and year close; O720 arrears; minimum wage at post; full and final settlement; registers, overtime,
  sandwich leave, comp-off, papers, training, the accident register.
- Wave 2. Purchasing: O723 freight bills; O733 receiving tolerance and one truck for several orders; O725 the vendor
  scorecard by value; pending and overdue order lines; the nightly reorder requisition, never twice; a screen for
  every purchasing endpoint. Sales: O722 cancel reopens the quotation and opportunity; O721 returns wait in an
  inspection bay; L22 billing and shipping per item; rate contracts; pending orders; freight terms; broker commission
  with 194H; tenders with EMD; samples and artwork approval; L13 CRM basics. Manufacturing: O724 cylinder
  re-engraving; O736 targets, wastage by stage, about fifteen analysis screens; L25 machine counters; L29 BIS and the
  ISI marking register; L11 step instructions and photo checks; L27 a recipe proposed from a closed run. Platform:
  Excel from every list, grouped and charted lists, shared views; notifications and sign-in history; Hindi, screen
  help, the company logo on every PDF, bulk update; L10 rules and staged approvals.
- Wave 3. GST: the GSP connection for e-invoices and e-way bills, provider-neutral, with a stand-in provider until
  the owner chooses one (IRN cancel in two steps); GSTR-9 and 9C; the statutory due-date calendar; L14 dated
  thresholds and figures; Form 26AS matched to customers' TDS; s.201(1A) interest and the 234E fee paid by challan;
  O833 broker 194H TDS reaches the challan and the quarterly statement; O848 credit reversed on free samples
  (s.17(5)(h)). Accounts: Schedule II depreciation, balance confirmations with letters and differences, vendor NEFT
  and RTGS files returned through the bounce path. Trade: L20 export papers (shipping bill, GSTR-1 6A, IGST refunds);
  L37 incentives and licences (scrips, advance authorisation, a bill of entry under licence, a scrip paying a duty
  bill, raised in rupees since O966). Portal: the customer portal and WhatsApp, with a stand-in provider until the
  owner chooses one. Fixes: O812 to O822 and O874 from wave 2.
- The squash (O879, decided by the owner on 26 December): scripts/squash_migrations.py replaced 635 migrations (2,420
  operations) with 23 (1,579). Of 107 special operations 14 were carried, 22 written again and 71 dropped; each
  carried step is run there and back by a migration test. A database built from the new history matches one built
  from the old (506 of 506 tables, catalogue and dump); the old database migrates nothing under the new code; a
  database stopped part-way through the old history is refused and sent to the tag (core.E879 and `migrate`
  itself). O880 records what it did not shorten: a build still takes minutes, per operation.
- The integration review: O967 (the TDS screens named the 1961 forms; each statement is now named for its quarter on
  the server, and the screens ask it); O966 (a duty bill took the customs party's currency); SQ1 and SQ2 (carried
  steps untested; the tag's push not enforced, now `scripts/gate/tagcheck.py` in finalize.py).

TIMINGS

O737 to O969 are what was seen and not fixed, every one in RISKS, O969 among them: the 27Q statement has no form named
under the 2026 Rules, so no 27Q from 1 April 2026 can be recorded until the tax adviser names it (STATUTORY_REVIEW.md
section 11, question 4). Still for people, not code: the tax adviser's questions in STATUTORY_REVIEW.md section 15
(wave 3 added more); the accountant's TDS and salary-tax rates (section 16); the owner's decisions O814, O815, O823,
O824 and O843; the GSP and WhatsApp providers; the plant's server, the Stage 0 export files and the outside address
for staff phones. The repository is still public; only its owner can make it private.

The third start failed one PostgreSQL-only test in pg-a: a dated GST figure test assumed a database built without migrations (gst 0003 carries the 2017 interest row on a migrated one). The test was fixed, not the code (7db2b6ed, the pg-a test fix), and the gate ran again with pg-b and pg-c first.
The fourth start's pg-b then stopped on 5 errors of 4,209, all one cause: on PostgreSQL the demo refused to load
at its export incentives, whose step booked an incentive (the period) and then received a drawback, sharing the
bank, which ranks before the period. A request does one or the other; the demo now shares the bank first
(658f4bd9). The fourth start's pg-c then showed a second stale test beside the demo's errors: the gate race,
PostgreSQL only, sent stocked rollers on a returnable pass from no shelf, which O730 refuses; its fixture now
stocks a shelf (94807aeb), and the sixth start gated that tip.
In the sixth start, ist ran twice. The first run reached its 9,000-second limit beside pg-c at 10,738 of 11,502
tests, none failed, so it had no verdict (exit 124): waves 1 to 3 took the browser tests from 186 to 350, and the
whole suite on two workers no longer fits the limit set before them. The second ran the same command on the same
clean tree, from a copy of scripts/gate whose only change was ist's limit, 14,000 seconds, beside pg-a and then
alone. lane.sh itself still says 9,000 on the branch: O970, to change with the next code gate.
