# What could still bite us

Kept current with the code: anything here is either a known limit, a
decision still owed, or a place the tests do not reach. Each says what
would go wrong, how likely it is here, and what to do about it. Remove
an entry only in the commit that removes the risk.

Last reviewed: 2026-10-09.

## Before the first real day

These are not code defects. They are what no test in this repository
can prove.

1. **No real person has used it yet.** Every flow was driven by tests
   written by the people who built it, in a browser, as each role. The
   screens open without error for all 20 roles (`apps/web/tests_browser_sweep.py`),
   but whether the plant's own clerks can find their way, and whether
   the words on the screens are the plant's words, is unknown.
   *Do:* the pilot in docs/PILOT.md: a fortnight, two or three people
   per desk, the same day's work in both systems, three numbers compared
   every evening, and the pass conditions written down before it starts.
2. **The import has never seen the plant's own files.** `import_csv`
   (docs/IMPORT.md) brings in parties, items, opening stock, open
   invoices and bills and the other opening balances, dry run first,
   each file whole or not at all. It was tested on files written for the
   tests. The old system's exports will have their own column names,
   date shapes and oddities. *Do:* fill the blank files `import_csv
   <kind> <file> --template` writes, dry-run every one on a copy of the
   database weeks before go-live, then `go_live_check`, and reconcile the
   opening-balance account to the old system's equity. It adds and never
   updates, and brings in no history and no open orders.
3. **The Docker deployment has run once, here, not on the plant's
   server.** On 2026-10-05 the image was built from this `Dockerfile`
   (with only this build environment's proxy certificate added), the
   stack started from `docker-compose.yml` on an empty database (about
   five minutes of migrations, 502 from Caddy meanwhile), the office
   application signed in over HTTPS through Caddy, and a backup was
   taken, restored into a scratch database, and restored over the live
   one, which dropped what was made after it. The plant's server, its
   network name and its certificate are still untried. *Do:* the same
   on the server, following RUNBOOK.md, before the pilot.
4. **Speed was measured on made-up data.** The perf databases hold a
   year and five years of generated documents; every search, list and
   ledger answered in under 1.1 s there. Real data has different
   shapes (one customer with half the invoices, very long orders).
   *Do:* re-measure the lists people complain about in the pilot.
5. **Backups are only as good as the last restore.** The runbook asks
   for a monthly restore check; nothing enforces it.
6. **The law's figures wait for the accountant.** `setup_statutory`
   loads them from statutory/, each with its source and unconfirmed:
   the TDS sections for 2025-26 and 2026-27 (194C, 194H, 194I, 194J,
   194Q, with the 2025 Act's section 393 beside them), the PF ceilings,
   the EPF administration charge and EDLI, ESI, bonus, gratuity, the
   professional tax and welfare fund schedules and the minimum wages.
   Nothing deducts or posts at a figure until the Controller confirms it,
   and `go_live_check` names each that waits. Several sources say the
   notification itself was not read. *Do:* the plant's accountant reads
   each against the Act and the notification and confirms it, and enters
   each vendor's PAN and section, before the first bill is paid or the
   first pay run posted.

## Known limits in the code

- **An invoice posted before g21 reprints today's names** (O218): the
  details a tax invoice prints are kept at posting (`Invoice.issued_as`)
  only from g21 on; an invoice posted earlier, with no record of how it was
  issued, prints the parties' current names and addresses. No real invoice
  exists before g21, so only test and demo data are affected.
- **Unit prices keep two places** (the owner's decision 23, O208): a price
  converted from another currency is rounded to the paisa per unit and the
  line follows that rate, so 1,000 units at 10 USD / 1.1 come to 9,090.00,
  not 9,090.91. The rate on the invoice is the one charged.

- **Pay slips posted before hr migration 0022** have no kept days, marker
  or wage base (`kept_paid_days is None`): they read the working pattern,
  holiday region, leave, register and PF settings as they stand, so a later
  edit restates them. Only months worked out after g20 are frozen. Nothing
  is invented for the old ones.
- **A run counted in a unit of another chain** (pieces of a kg item) cannot
  be released ("Cannot convert pc to kg"), so `check_output`,
  `outside_earned`, `conversion_earned` and `time_variance_minutes` read a
  date-independent factor. Were such runs ever allowed, those four would
  need each entry's own day's factor (g20 review R10).

- **Approvals seeded before sales 0064 whose notes name no figures**
  (the rest of O200, closed in g20): a line cut after the seed keeps what
  it held, and total and margin stay empty. The history cannot tell what
  was approved; g20 matches what it can (a charge line by its charge's
  name).

6. **Permissions are by model, not by record, except for leave and a
   rep's customers.** Anyone who may post invoices may post *any*
   invoice. Two things are scoped to the person: leave (people read their
   own and their reports' requests, and their manager chain or HR
   decides), and customers. A sales rep sees, sells to and changes only
   the customers carried by them (each customer's sales terms name its
   rep), with their orders, quotations, invoices and the sales and
   receivables reports; a customer they make is theirs. Everyone else
   holds `sales.view_every_customer` and sees all. A login that reads
   parties without that permission and is nobody's rep sees no customer:
   a custom role made outside `setup_roles` must be given it.
   `go_live_check` names reps who carry nobody and customers no rep
   carries. Nothing else is scoped to the person yet. *Likely to matter:*
   a purchasing team split by vendor.
7. **Sign-in guessing is limited by name and address together.** Ten
   wrong in fifteen minutes lock that name from that address only, so a
   colleague cannot lock someone out from their own desk; fifty from one
   address lock the address; a hundred at one name from anywhere lock
   the name, which takes a script, not a grudge. The address is read
   through Caddy (`DJANGO_TRUSTED_PROXIES=1`); add a proxy in front of
   Caddy without raising it and every sign-in shares the proxy's address.
8. **GST is compiled, not filed.** Opening invoices and bills from the
   import are marked and left out of every return and e-invoice: the old
   system reported them. A rate difference or a return on something the
   old system invoiced is a **credit note with GST** on the opening
   invoice (its own lines and tax): it reduces this month's output tax,
   is reported in GSTR-1 against the old invoice's number and date, and
   is e-invoiced against them. For an unregistered buyer the old
   invoice's full value is asked, since it decides whether the note is
   reported as a large one; for a registered buyer it is optional, and
   without it nothing stops notes crediting more than the old invoice
   was for (what was owed on it is not what it was for). The mirror on bills, a debit note with GST,
   takes the input tax back. The old system's number is the opening
   invoice's reference, so that reference must be the number exactly as
   it was filed. **Filing:** GSTR-1, GSTR-3B and ITC-04 are
   built; e-invoice and e-way bill payloads are built. Nothing is sent
   to the GST portal or NIC: someone uploads them. A payload the portal
   rejects is found out there, not here.
9. **One company.** `Company.get()` is a single row. A second legal
   entity is a second installation.
10. **Stock value as of a past date replays history.** On five years of
    generated data, the valuation report as of a date before the latest
    fold took about 1.0 s; it grows with the movements before the
    oldest usable fold. Today's value is fast (about 0.14 s).
11. **"Orders to ship" and "orders to receive" pass a list of order ids
    to the database.** On SQLite this fails past 32,766 open orders. Not
    a concern on PostgreSQL, which is what production runs.
12. **Components sent to a subcontractor and brought back by a stock
    transfer still count as sent.** `issue_components()` then sends
    nothing by default; send what is needed with explicit `quantities`.
13. **Only Chromium is tested.** The browser tests run Chromium; Firefox
    and Safari have never opened the office application.
14. **The sweep proves screens open, not that their numbers are right.**
    Numbers are proven by the model and API tests and by the documents
    being read back from the ledger; a screen that formats a right
    number wrongly is caught only where a flow test reads that cell.
15. **TDS stops at the list.** The quarter's deductions are listed as
    26Q reads them, but no return file (FVU) is produced and Form 26AS
    is matched by hand. Tax is deducted on a bill, not on an advance
    paid before one, and payments abroad (section 195) are refused. A
    year's threshold is reckoned in bill-date order: a bill entered late
    for an earlier date does not re-reckon the deductions after it.
16. **Reverse charge: the credit set-off is the portal's.** The
    self-invoice is raised as the bill posts (by hand past Rule 47A's
    thirty days), it and the payment voucher print, the tax is paid in
    cash by challan, and 3B's 6.1 working splits what credit may set off
    from what is cash and foots the cash to the ledger. Not built: how
    much of the other tax the credit ledger pays (no credit ledger is
    kept here), and the payment voucher is issued by hand from the
    payment, not as it is applied. The reverse-charge taxes are chosen on
    the bill line: IGST from another state, CGST and SGST from inside it.
17. **MSME interest is shown, not posted, on rules the accountant has
    yet to confirm.** Days run from the day of acceptance kept on the
    bill. Interest (three times the confirmed bank rate, monthly rests)
    is worked for the list and the year's note; interest paid to a
    supplier is not recorded, so the note's "interest paid" is empty and
    further interest in later years is not worked. A Udyam number is
    checked for its shape, not against the registry.
18. **A claim credit is not undone.** Like every credit note it is a
    posted correction; a claim credited in error is answered by a new
    invoice for the amount, not by reversing the note.
19. **Gratuity is the Act's arithmetic, with no actuarial valuation;
    the bonus's surplus is not worked out.** The statutory bonus is
    seeded (BONUS, BONUS-PAID), given to everyone paid basic or DA at the
    dated least per cent, and worked out for each accounting year: thirty
    days' work before it is owed, the statement, the Controller's
    declaration within the dated 8.33 to 20%, the payout on a month's
    pay, and their reverses. The per cent above the least is typed by the
    Controller; allocable surplus and set-on and set-off (ss.15-16) are
    not worked out. Gratuity is seeded (GRATUITY, 4.81% of basic and DA a
    month into 2470 Gratuity provision, charged to 6120) and given to
    everyone paid basic or DA; go_live_check names anyone without it. The
    payout on leaving is the Controller's, through the API: a posted
    payment to the leaver against that provision, of exactly what the
    Act owes on the leaving day (15/26 of the month's basic and DA last
    drawn for each counted year, after five years, or on death or
    disablement whatever the service), kept as worked out; void is its
    reverse, and the leaving or start date is not moved under one that
    stands. Not worked out: an actuarial valuation (AS 15, Ind AS 19), so
    the provision understates once wages rise and keeps the part year
    the Act does not count; service before the first run, which is
    booked to the provision by journal; a piece-rated worker's three
    months' average (s.4(2) proviso); payment to a nominee or heir on
    death (the payment goes to the person's own party). The ceiling is a
    constant (O551). No screen lists or makes payouts yet; the gratuity
    list is the liability on last wages.
20. **An e-way bill per truck needs the truck tied to its invoice.** A
    delivery records the invoice its goods travelled under (tied as the
    order is invoiced or the delivery posts, or on the delivery's page),
    and each truck gets its own e-way bill at its share of the invoice.
    Not split: a delivery billed on two invoices, and an invoice whose
    goods lines name no order line or one order line twice. Both are
    refused in words, and the invoice then takes one bill with the
    transport typed. A sale's e-way bill is still made from its invoice,
    so a truck that leaves before the invoice posts has no bill of its
    own at the gate (O559).
21. **A proof of delivery is kept as the paper, and nothing reads it.**
    The signed copy is kept on the delivery as a scan or a photograph
    (PDF, JPEG, PNG, up to 20 MB) once its receipt is recorded; a better
    copy is added, never swapped. The date, the signatory and the
    customer's GRN number are still typed from it.
22. **Tape line settings are typed from the line, not read from it.**
    They are as good as the shift's habit of entering a change when it
    is made; a run with no setting recorded traces only to its granule
    lot, as before.
23. **The licence calendar is read, not sent.** A licence due for
    renewal shows on its list until the morning checks (22 in the plant
    review) put it in somebody's inbox; nothing mails anyone yet.
24. **Attendance is a punch file pasted in, not a reader on the wall.**
    The biometric reader's export is read as CSV (employee number, date,
    shift, in, out) and checked whole; nothing talks to the device. A
    row with one punch is listed to be entered by hand, not guessed at,
    and how late somebody was needs the row's shift code to be a shift
    the plant keeps.
25. **Kilogrammes on the daily report are what was weighed or what the
    item converts to.** Rolls and doffs carry their weight; a sack
    converts through its specification; a section whose output nothing
    converts shows its unit and no kilogrammes, and its kWh a kilo is
    blank rather than wrong. The kilogramme is the weight unit coded
    kg. The kWh is the section's meters' whole draw for the day, idle
    included, laid against its good output.
26. **Maximum demand and power factor are copied off the board's meter
    by hand.** The highest demand shown for a window is the highest any
    reading in it carried, which is the board's own figure only if
    somebody read the meter before the board reset it at the month's
    end; nothing reads the meter itself.
27. **Imported shipment history is as good as the old system's
    register.** A month is one net figure an item and a warehouse,
    with no deliveries behind it to trace; the forecast reads it as it
    reads its own months. A month this system shipped in is refused,
    so the two cannot overlap, but a figure typed for the wrong item
    forecasts the wrong item.
28. **The bank statement groups stock by the class set on each item.**
    An item nobody classed shows on its own "unclassified" line rather
    than in a class, so the statement is honest and incomplete until
    the stores set them. Debtors are cut at ninety days, the aging's
    own buckets; a bank that cuts at sixty reads the aging. The margins
    are typed each time, not kept, and the statement is read, never
    stored: last month's is reproduced by asking for its date, and a
    posting dated back since then changes it.
29. **Packing is expensed as the bale is pressed, not added to the
    sacks' value.** The cover, straps and label leave stores under the
    packing reason's account the moment a bale is sealed; a bale broken
    afterwards keeps them consumed, because they were cut. A sack with
    no recipe packs with nothing drawn, which the bale shows.
30. **Finding a record searches what is written on it, five of a kind
    at a time.** Numbers, codes, names and lorry registrations; not
    amounts, dates or the text of a note. A rep finds only their own
    customers' documents, as their lists show.
31. **A CSV is the screen's columns, every page of the current
    filter.** Values go out as the server sends them (exact money and
    quantities, ISO dates); a column the screen renders from several
    fields leaves as its raw value. It is built in the browser, so a
    list of a hundred thousand rows is a wait.
32. **A spare's life is the gap between placements at the same
    position, as the fitters recorded them.** An issue not told the
    position leaves no gap to read. The critical list counts the spare
    on every shelf, not the maintenance store alone.
33. **The morning checks know eighteen questions.** Maintenance and
    calibration due, licences, MSME days, attendance, deliveries
    unsigned, freight unbilled, invoices and bills past due, four kinds
    of draft over two days, stock under level, meters unread, complaint
    actions overdue, a rep's follow-ups due. Anything else still waits to be asked. The mail
    needs a mail server named (RUNBOOK.md) and a cron line; the home
    page needs neither.

## Open defects

Each one has been seen in the code and not yet fixed. The 8 October
audit and its fix agents found them. A row comes off only in the commit
that fixes it, and that commit's message names its id; the fix has a
test that fails without it. Severity is the integrator's judgement:
**crash** (an action fails for everyone), **books** (money or stock
comes out wrong), **race** (two people at once), **rule** (a check
missing), **minor**.

| Id | Area | Defect | Kind | State |
|---|---|---|---|---|
| O153 | gst | The e-way bill's `transactionType` is 2 (bill-to-ship-to) for delivery to the buyer's own other address, where NIC's meaning is a third party (gst/ewaybill.py:366). The tax adviser to decide | statutory | decide |
| O166 | gst | Raised as "the e-way bill codes a sales delivery as a delivery challan (CHL)". Read again on 28 November, it never did: the challan seen was a job-work return's (_delivery_payload, which refuses a sale's delivery, "its goods move on the invoice's e-way bill", since 7b4a130 of 28 September). A sale moves on its invoice (INV), and in lots each lot but the last on its challan and the last on the invoice (Rule 55(5)). Open until the tax adviser confirms both; question 2 of the owner's doc "Questions for the tax adviser and accountant" (seen 2026-10-10) | statutory | confirm |
| O214 | hr | The deduction cap (half the wages) applies on a leaver's final slip only; the Payment of Wages Act ceiling applies to every wage payment. The accountant is to confirm the ceiling for this plant (seen 2026-10-14) | statutory | open |
| O224 | hr | The contract-labour registers follow the Contract Labour Act, which the Occupational Safety, Health and Working Conditions Code replaced from 21 November 2025; the registers the Code asks for are to be confirmed with the adviser (seen 2026-10-14) | statutory | open |
| O248 | purchasing | An approval given before purchasing 0075 has no kept figures: each change to such an order is held to the order as it stood just before that change, so a second change can be refused though the approval covered it (errs on refusing) (seen 2026-10-16, fix_purch) | rule | minor |
| O240 | hr | A month's professional tax is taken once, on the month's wages, less what other runs of the month took (g21). If the earlier run of the month is voided after a later run took the month's figure and is never run again, the later run keeps what it took on wages that are now lower: 110 on 12,000 where the slab for the wages left may be less. Nothing gives the difference back (seen 2026-10-15, rereview) | rule | open; the accountant says whether a refund in the next month is the practice |
| O346 | manufacturing | tests_review_qrecall TheColumn failed once with TransactionManagementError under --parallel 2 and passed alone and in the next run: a test the machine's speed decides is a defect (seen 2026-10-21, fix_floor; docs/handoff/reports/g23_fix_floor.md). Its traceback was lost: tblib was not installed, so the parallel runner could not pickle it and stopped the run (calc_fix_floor/suiteF.txt). tblib is pinned since c6105e4. Not seen again in any gate log g25 to g30 nor in 12 runs at --parallel 2 under three CPU-bound loops (2026-11-09, g31): when it recurs, read its traceback before changing anything | rule | open |
| O351 | sales, purchasing | A waiting draft note blocks a hand credit with no expiry. Decided: it waits until AR posts or deletes it; the screen says which draft holds the line (seen 2026-10-23, review_trade2) | rule | minor |
| O375 | inventory | Inventory 0040 gives a row its document's booked figure only when it is the only movement under that reference on its inventory account; rows sharing a reference (multi-line deliveries, voids) keep the replay's figure, each named in the migration's summary (seen 2026-10-24, fix_books3) | books | minor |
| O377 | purchasing, inventory | Latent, on data no installation holds. First half, probed on 6224a3b (2026-11-25): a return of a receipt whose consumption reads as nobody's (_restore_components' legacy branch; the tests make one by renaming its consumption notes) with two standard-costed lines cannot read what went in off the receipt's entry (_standard_went_in answers only for a receipt's one standard line), so each component comes back at the rate it last arrived at. Frames 5 at 3 and 5 at 5 at the job worker, consumed at 40.00, came back at 50.00: the shelf and the books 10.00 up and a 10.00 variance gain nobody earned; at one arrival rate it nets to nothing. Second half: inventory 0040 reading the net of every entry under a reference matters only to a database upgraded across it with data, and no such path was found. No installation holds either: the first, on 2 November, started from nothing, after both (seen 2026-10-25, review_books3) | books | latent |
| O385 | gst | A part debit note on a self-invoiced reverse-charge supply leaves the self-invoice at its full tax while GSTR-3B 3.1(d) shows the reduced tax. A self-invoice cannot be edited, and which document records the reduction is the tax adviser's (review_rcm F5; its probe test_5 is marked expected to fail) (seen 2026-10-27, review_rcm) | statutory | decide |
| O387 | gst | A self-invoice cancelled after its reverse-charge tax is paid does not reverse the credit in GSTR-3B table 4(B); whether and where the law requires it is the tax adviser's (seen 2026-10-27, fix_rcm) | statutory | decide |
| O389 | assets | Disposals recorded before g24 carry no disposal_proceeds, so the tax schedule reads their sale as nil; a backfill from each disposal entry's proceeds line was not written. No live plant holds any (seen 2026-10-28, fix_yearend) | books | minor |
| O391 | core | The database role that owns the tables can still disable a books-log trigger; the health check names a table without its trigger. Stopping the owner needs the database administrator's own controls (seen 2026-10-27, fix_audit) | security | latent |
| O449 | gst | The e-way bill builder names the buyer as consignee on a bill-to/ship-to supply: _invoice_payload sends toGstin/toTrdName as the buyer with the third party's address and no ship-to party's GSTIN or name, and _delivery_payload (a challan) sends the customer's GSTIN at a delivery address that may be another party's (apps/gst/ewaybill.py:281, :491). The e-invoice names the consignee since O152; check the portal schema's ship-to fields with the tax adviser, with O153 (seen 2026-11-05, fix_trade3) | statutory | goods sent to a third party on an e-way bill |
| O500 | purchasing | MSMED Act readings the code cannot settle (g34 O498): a bill with no terms is read as nothing agreed, so the Act's 15 days apply (an unwritten agreement would put it under the 45-day cap); and while an objection stands on a no-terms bill the bill's own date is used, as the Act gives no day. The tax adviser confirms both (seen 2026-11-09, g34) | decide | MSME bills with no terms |
| O538 | hr | statutory/provident_fund.csv:6-7 holds an EPF ceiling of 25,000 from 2026-09-17 marked "Gazette not read", and a rule that the whole of September is paid at the ceiling standing on the 30th. Unconfirmed figures in a statutory file: at 25,000 the EPS share of a member above it is 2,082.50, not 1,250. The accountant confirms the notification and the split-month rule, or the row comes out of the file (seen 2026-11-11, g37_stat; /home/user/work/reports/g37_stat.md) | statutory | decide: the accountant |
| O540 | web | The demo bills woven PP sacks under HSN 63053300 at 18%. The reviewer recalls PP woven sacks placed under 3923 by circular. Demo data only; the plant enters its own codes, and the accountant says which (seen 2026-11-11, g37_stat; /home/user/work/reports/g37_stat.md) | statutory | demo data |
| O550 | web (demo) | load_demo seeds BONUS but gives it to nobody (it calls seed_payroll, so `give_statutory_accruals` never runs) and go_live_check's Bonus line names all 14 people. Giving it would refuse every demo run: the demo loads no Maharashtra minimum wage (statutory/minimum_wages.csv holds West Bengal only) and the bonus ceiling reads it (load_demo.py:222-233) (seen 2026-11-12, g38_hr) | rule | demo |
| O561 | hr | On death the gratuity is paid to the nominee or heir (s.4(1) proviso, Form F nomination), but GratuityPayout refuses a payment to anyone but the employee's own party (gratuity.py save, "went to ... not ..."), and no nomination is kept. Scenario: Q dies at 3 years 5 months, 25,961.54 paid to the spouse's party: refused (seen 2026-11-13, g39_grat) | statutory | decide |
| O562 | hr | A leaver whose runs never accrued GRATUITY into the payment's account cannot be paid through GratuityPayout (gratuity.py save, "no run accrued ... gratuity there"). Scenario: go-live 1 July 2026, a journal of 51,923.08 to 2470 for L's past service, L leaves 3 July before July's run: refused, though the provision holds the money. Which account counts as a leaver's provision when no run accrued one is for the owner and the accountant (g41 probe, 15 Nov): the GRATUITY component's liability account kept on the payout; a journal line naming the person (go-live journals do not today); any account runs accrued anyone into (no help before the first run); or a provision account set once in company settings. And whether the payout checks the provision holds enough for the person (seen 2026-11-13, g39_grat) | rule | decide |
| O563 | hr | Gratuity's five years are counted as complete years of service(). Whether s.2A's continuous service (240 days worked in a year counted as the year, applied by some High Courts to the fifth year) makes 4 years 8 months payable is for the accountant; coded: refused (seen 2026-11-13, g39_grat) | statutory | decide |
| O592 | web (tests) | On bba172d the sqlite lane's browser sweep (tests_browser_sweep SalesBuyingAndBooksSweepTests, role Auditor) failed with "Navigation failed because page crashed!" while the migration lane (two workers, about 8 GB) and an agent's migration run (about 4 GB) held 12.9 of 16 GB: Chromium's renderer most likely ran out of memory. The gate now keeps browser lanes (sqlite, pg-c) off the migration lane; whether it recurs without that is the next sqlite run's answer. A failure the machine's load decides is a defect, not a flake: if it recurs, the sweep should say which page and how much memory was free (seen 2026-11-15, g42 gate) | test | minor |
| O595 | web (tests) | On deb1ab7 the ist lane failed tests_browser_lut (LutAndSeededDefaultsInTheBrowserTests): "Mark reviewed" never appeared within 30 s on /app/settings/seeded-defaults/<pk>. Alone under Asia/Kolkata it passes in 5 s. It ran beside the twelve-app migration lane and pg-a, the second browser failure beside a migration lane in a day (O592): the gate now runs no browser lane (sqlite, ist, pg-c) beside mig. A test the machine's load decides is a defect: if it recurs alone, record what the page showed (self.problems, a screenshot) before changing anything (seen 2026-11-16, g42 gate) | test | minor |
| O679 | hr | A pay run voided on a day before a later run of its month was posted books its change to the month's EPF administration charge and EDLI as worked with that later run standing (pf_charges.book_the_month), dated the void's day. Two June runs of 15,000 of EPF wages each at 0.5%, the second posted on 1 July: the first books 500 and 75, the second 0 and 75; the first voided on 5 July, dated 20 June, takes 75 of EDLI off on 20 June and leaves the least a month, so PF payable and statutory_liabilities as of a day from 20 to 30 June read 500 owed for June where no run of it then stood. The two agree, and from 1 July on they are right; only the days between read wrong. Putting it right dates again the change the later run's post booked, an entry already posted (seen 2026-12-13, g94 review; worked by hand, not run) | books | minor |
| O709 | deploy | deploy/media_copy.sh keep sees a change by modification time alone: a file rewritten in place that keeps its old modification time (cp -p or touch -r from another file, an unpacked archive) is not copied, so the copy holds neither its new bytes nor a version, and a restore puts back the old ones. Django's storage never rewrites a file today (seen 2026-12-17 in code by the dep2 agent, g130) | data at a moment | latent |
| O721 | sales | A complaint settles by credit note only, never by return and replacement (manufacturing/complaints.py:151); the plan is in wave 2's sales report. Its other half, a return waiting in a quarantine bay with a reason and an inspection before it can be picked, was done in wave 2 | rule | open |
| O737 | gst | The filed-month refusal (O727) reads GstReturnFiled without a lock (accounting/mixins.py month_reported_in), and GstReturnFiled.save takes none: a filing recorded at the same moment as a post dated in that month lets both through. Needs a PostgreSQL race() test | race | open |
| O740 | gst | 4(B)(1) can be negative: a debit note on a 17(5)-blocked line returned in a later month than its bill gives back more than that month took (gst/reversals.py s17_5_reclaim, returns._reversals); the portal refuses a negative figure | statutory | open |
| O741 | gst | A debit note on a bill whose credit lapsed under s.16(4) is held in itc_held for good (gst/itc.py, the is_note branch): never claimed, never listed as lapsed | minor | open |
| O743 | gst | s.50(3) interest on credit wrongly availed and used, due alongside a Rule 37 or 17(5) reversal, is not computed; and the set-off's s.47 late fee counts days to the set-off's date, taken as the filing date (gst/setoff.py) | statutory | open |
| O744 | gst | The unbooked-review warning shows only when open_month(today) is the month compiled (gst/returns.py _reversals): a late 17(5) reversal landing in an earlier open month compiles with no warning | minor | open |
| O745 | assets | A fixed asset keeps only its latest disposal_entry and reinstatement_entry (assets/models.py dispose/reinstate): disposed, reinstated, disposed again, the first pair is kept by nothing and reads as entries keyed by hand (hand_movements) | books | open |
| O746 | assets | Disposal reads paid_into.holds_money unlocked rather than through hold_money_account, and _refuse_while_invoiced reads the buyer's proceeds lines without lock_rows: a sale invoice posted as the asset is reinstated can let both through (assets/models.py) | race | open |
| O748 | accounting | Cash-flow classification limits (accounting/annual.py): interest accrued onto the loan account itself reads as paid with a matching loan increase; an asset sold on credit leaves its receipt in operating, not investing (AS 3 para 15(b)) | books | open |
| O749 | accounting | The Schedule III MSME split reads each vendor's Udyam category as it stands today (annual._micro_and_small_dues), so the comparative year uses today's category; purchasing keeps the category each bill was booked under (Bill.msme_category) | rule | open |
| O750 | accounting | A bank rule's "record" proposal on a foreign-currency (EEFC) bank keys the payment at the line's amount with no rate; untested, and should refuse or ask for the rate (accounting bank rules) | rule | open |
| O751 | accounting | load_demo's accounts carry no Schedule III heading: 20 report under worked-out headings, 2470 Gratuity provision among them as an other current liability (a long-term provision) | minor | open |
| O752 | inventory | An indent's and a store issue's machine is a free-text code (inventory/issues.py): inventory may not import manufacturing, so "LOOM-3" and "LOOM-03" are two machines and nothing checks either | rule | open |
| O753 | purchasing | A requisition line raised from an indent (requisition_from_indent) can be edited above the shortfall: indent 10, 7 issued, 3 passed, line edited to 30, and 27 more than wanted are bought against the indent | rule | open |
| O755 | inventory | StockCount.freeze reads frozen_by(warehouse) before any lock and holds only the positions of items that have moved there: two draft counts of one warehouse can both freeze, and an item's first receipt can land as the freeze is taken (inventory/adjustments.py) | race | open |
| O756 | inventory | The movement summary asks inventory.view_stock_value though it carries quantities only (StockReportViewSet "movements"): Warehouse Staff cannot read what moved in their own store | rule | open |
| O757 | inventory | from_indent makes lines with no lot or bin, so filling an indent for a batch-tracked item fails outright: the line is refused "is tracked; say which batch" (inventory/issues.py) | rule | open |
| O759 | inventory | StockTransfer.receive's docstring says quantities are in the line's unit; they are moved and compared in stocking units, so a line of 2 cases of 12 receiving "1" receives 1 each (inventory/transfers.py; mistake 1) | rule | open |
| O760 | inventory | The Security Guard, who writes gate passes, holds neither view_lot nor view_storagebin, so cannot name the batch or bin a returnable pass's stock leaves from; approval refuses it and the Stores Manager must add the lines (gate_api.py) | rule | open |
| O761 | inventory | ABC/XYZ consumption nets a receipt that gives back an issue only when the receipt names it (StockMovement.gives_back), and only a return to stores does: manufacturing's material return, sales' customer return and the components purchasing puts back when a subcontract receipt is returned (GoodsReceipt._restore_components) name nothing, so what they bring back still reads as used (inventory/classification.py) | rule | open |
| O762 | inventory | post(uncounted_as_nil=True) cannot complete when the nil lines take the count past the approval limit: the lines are made inside post and each withdrawal asks the limit (inventory/adjustments.py) | rule | open |
| O763 | inventory | Returnable gate passes already approved when migration 0056 runs have no from_warehouse or repair_warehouse (set only in approve()), and no data step fills them (inventory/gate.py) | rule | open |
| O764 | inventory | The returnable packaging ledger is inert from sales and purchasing: nothing calls record_for_document() or cancel_for_document() on a delivery or receipt (inventory/packaging.py); only hand-keyed movements are kept | rule | open |
| O765 | hr | Comp-off's allowance and the leave summary still read by calendar year (hr/models.py entitlement_for): January shows comp-off entitled 0, taken 1, balance -1 though the request drew on a December grant | rule | open |
| O766 | hr | Comp-off rules not held: closing a comp-off policy is not refused and writes carry rows nothing reads (hr/leave_year.py); a multi-day request is checked on its first day only (compoff.short_of_grants); take_by is stored and never enforced, so a grant never lapses (mistake 1) | rule | open |
| O767 | hr | PayslipLine keeps no pointer to the ArrearsMonth it pays: base_lines tells an arrears line from the month's own by amount, rate and a null quantity, and paid_to(besides=) counts a slip carrying only an earlier revision's arrears as paid on the new rate (hr/arrears.py, payroll.py) | rule | open |
| O768 | hr | GratuityPayout and SalaryAdvance creation do not ask what_the_payment_settles (hr/gratuity.py, advances.py): one payment can settle one of them and a payslip or settlement too | rule | open |
| O769 | hr | Arrears are filed as the paying month's wages: PF on arrears falls under the paying month's ceiling and the ECR sums them there; EPFO expects them against their own months (hr/payroll.py) — accountant to confirm | statutory | open |
| O770 | hr | Arrears re-price only the revised component's line in each paid month: overtime paid in those months stays at the old ordinary rate (hr/arrears.py) | books | open |
| O771 | hr | The sandwich rule looks back only (LeaveRequest.sandwiched_before): Monday approved, then the Friday before asked, neither counts the weekend; 2 days where the policy means 4 | rule | open |
| O772 | hr | check_hours counts a present day at hours_a_day whatever its punches say (hr/labour_registers.py): a ten-hour shift marked present with no overtime reads as eight | rule | open |
| O773 | hr | The wages register leaves out contract workers (labour_registers.wages_register), whose register is the principal employer's where the contractor's is not kept; the accident register has no ESI accident report (Form 12) and counts days lost from the return date only (people_records.py) | statutory | open |
| O774 | hr | EmployeeDocument has no edit guard though the module says papers are renewed, not edited forward: pushing a lapsing fitness certificate's expires_on forward is allowed to anyone holding change (hr/people_records.py) | rule | open |
| O775 | hr | The minimum-wage lookup orders by -effective_from before zone (hr/minimum_wages.py:28): a newer state-wide row beats an older row for the person's own zone, against the docstring's "a zone's own before the state's" | rule | open |
| O776 | hr | A salary transfer file is marked paid only by payments against net pay payable, and Money paid makes those one person at a time: no screen pays a whole run's net in one payment (hr/bank_file.py SalaryTransferFile.mark_paid; demo November's unpaid net 5,35,322.00) | rule | open |
| O777 | accounting | Money paid lets the Controller book a payment against any account that is not money, an inventory account included (Dr Inventory / Cr Bank): accounting cannot tell an inventory account from staff advances without the inventory module (accounting/money.py refuse_what_a_payment_may_not_settle) | rule | open |
| O778 | accounting | An account that no company setting and no posted invoice or bill names (receivables in a company with no default receivable) counts as "anything else", so only a post_journalentry holder may book a payment against it (accounting/money.py) | minor | open |
| O779 | accounting | A bank statement line is matched by hand as the return of any voided payment, and auto_match can pair a receipt voided by mistake with two unrelated lines dated after the void, in order, within five days (accounting/models.py BankStatementLine.match, BankStatement.auto_match never_shown) | minor | open |
| O780 | hr | Two overtime components in force on one day both pay the same hours, and the run says nothing (hr/payroll.py) | rule | open |
| O781 | hr | An ordinary-rate component with two rows in a month whose first row's share rounds to 0 rupees drops that line, so its hours read as unpaid though the next line's rounding took the money (hr/payroll.py) | minor | open |
| O782 | hr | PayslipLine.quantity's help text says piece work only; it also holds overtime and ordinary-rate hours (hr/payroll.py; changing it needs a migration) | minor | open |
| O783 | gst | The GST ledgers' openings take no negative liability already carried on the portal, so a plant that held one before its first set-off here overpays in that set-off (gst/models.py GstLedgers.opening) | statutory | open |
| O784 | web | A read-only pick whose field names no view permission shows the server's `<key>_name` without the code its picker shows, and with no name sent reads the record, a 403 for a reader who may not read it: parties/partyFields.ts:15, stores/CustomerReturnForm.tsx:43, gst/BlockedCreditForm.tsx:32, accounts/BankStatementForm.tsx:78, sales/SuppliedItemForm.tsx:19; hand-built forms (money/PaymentForm.tsx) show the server's name too | minor | open |
| O785 | web | About 119 hand-built form boxes take Field's id and drop its describedBy, so a box is not linked to the refusal or hint under it and a screen reader reads neither (frontend/src/modules/**, e.g. sales/OrderForm.tsx:185-205) | minor | open |
| O786 | web | Testing Library's findBy/waitFor wait 1 s and vitest 5 s by default, so a frontend test full of findBy is decided by machine speed: Lines.test.tsx failed cold at load 20 waiting for the sign-in answer (frontend/vite.config.ts: set asyncUtilTimeout 5000 and testTimeout 15000 in a setup file) | minor | open |
| O787 | web | apps/web/tests_browser_sales.py take_order waits 30 s for the item option and timed out at load 17, passing alone: its result depends on machine speed | minor | open |
| O788 | accounting | A payment's page reads "not yet applied" for what a payslip, a settlement or an advance took: PaymentSerializer.get_unallocated counts only invoice and bill allocations (accounting/serializers.py:247) | minor | open |
| O789 | accounting | BankRule.account's help text still describes posting only, though a party rule now uses it for what the money settles; and BankRule._check runs on every save, so a staff party rule kept from before with no account cannot even be switched off (accounting/bank_rules.py:55) | minor | open |
| O790 | accounting | Money received shows the shared refusal of refuse_what_a_payment_may_not_settle beside its Settles box, worded for paying out ("net pay payable for pay ...") on a receipt from staff (accounting/money.py) | minor | open |
| O791 | hr | Owed back (ShortfallSettlementForm) has no Advance field, so an advance or loan a leaver's final pay could not recover in full (O262) is settled only through the API | rule | open |
| O792 | hr | A settlement's pay() checks the payment against the company's net pay payable as it is now, not the account post() credited, and keeps no posted net pay account: a setting change between post and pay refuses the right payment and accepts one against the new account (hr/settlement.py:505, 571; audit shape kept_settings_read_live) | books | open |
| O793 | hr | A remittance's Paid by asks only direction and posted, so it offers voided payments, payments against another account and payments a slip or file already took; the server refuses only after the pick (frontend/src/modules/payroll/RemittanceForm.tsx:5) | rule | open |
| O794 | web | RecordScreen's pick editor drops the row RecordPicker gives its onChange, so no later field can narrow its picker by an attribute of a record picked above it (frontend/src/views/RecordScreen.tsx:373) | minor | open |
| O795 | inventory | ABC/XYZ consumption also counts as used what is not: drawing consignment stock into ownership (purchasing draw_consignment ~6436, a change of owner) and a job-work customer's goods sent back (manufacturing/inward.py _movement ~63); a return to the vendor is told apart only by reading its note, not by StockMovement.gives_back (purchasing GoodsReceipt.post ~7764, _move_consignment ~8329) | rule | open |
| O796 | sales | Three refusals print a stock quantity raw (float noise on SQLite): the ship refusal (sales/models.py ~5401), "Only {on_hand} ... still on the shelf" (manufacturing/inward.py ~227) and "The subcontractor is short ..." (purchasing/models.py ~8563); use shown_quantity | minor | open |
| O797 | inventory | The Movements list filters its dates by occurred_at while the reports use booked_on (inventory/views.py ~258); StoreIssueLine.returned() returns a raw Sum and runs one query per line on the store-issue list (inventory/issues.py ~474) | minor | open |
| O798 | web | ReportView has no 'pick' parameter, so the movement summary's searchable item picker sits above the report's header instead of in it (frontend/src/views/ReportView.tsx) | minor | open |
| O799 | web | While the next search is out the command palette keeps the last search's record hits, and Enter opens found[active], a record found for what was typed before (frontend/src/shell/CommandPalette.tsx:86,121) | minor | open |
| O800 | purchasing | The bill-line editor offers no expense-account field, so a non-stocked line's account comes only from the company default in Settings > Company (frontend/src/forms/Lines.tsx) | minor | open |
| O801 | gst | carry() brings nothing forward while the month before has no set-off, so 6.1 for the month after shows its whole output as payable with no warning that an earlier month's carry is still to come (gst/setoff.py) | minor | open |
| O802 | gst | 3.1(d) below nil is not handled like 3.1(a) and (b): a month whose reverse-charge debit notes exceed its reverse-charge bills shows a negative tax payable, cash-only and still-to-pay in 6.1 (gst/returns.py _below_nil) | statutory | open |
| O803 | gst | With only debit notes held and no bill, the held-credit warning keeps its second sentence alone and "of it" refers to nothing (gst/returns.py, O738's wording) | minor | open |
| O804 | sales | A sales debit note's draft refused for its filed month is named as an invoice: Invoice.__str__ tells only CN from INV (sales/models.py:2337) | minor | open |
| O805 | web | Delete draft (forms/deleteDraft.ts, bill and invoice) is offered while the form holds unsaved edits; it navigates without clearing them, so the leave guard asks again and the screen can stay on "Deleting..." for a record that is gone | minor | open |
| O806 | web | useDraft's touched set is cleared only by reset(), and the detail route serves a saved record and /new with one element under an unkeyed Outlet: going from a saved record straight to /new keeps the boxes touched on the record before (frontend/src/forms/useDraft.ts:119) | minor | open |
| O807 | hr | AttendanceDay.save's three refusals print the day as ISO (hr/attendance.py:118, 123, 126), and the punch file passes them on; settlement "1 days late" (payroll/SettlementForm.tsx:45, Settlements.tsx:12), gratuity "year(s)" (hr/gratuity.py:223, 260); payroll/words.ts clock() duplicates lib/format.ts clock() | minor | open |
| O808 | hr | Bonus.tsx counts rows with Number() of money strings (frontend/src/modules/payroll/Bonus.tsx:36-37) | minor | open |
| O809 | hr | No test fails if the new pay revision's Component list stops asking revisable=true (frontend/src/modules/payroll/PayRevisionForm.tsx:7): the test opens only a saved revision | minor | open |
| O810 | inventory | The store-issue line adder's fields are now a named function (StoreIssueForm.tsx lineFields), which apps/web/tests.py EveryAdderSendsWhatItsListRequiresTests does not read, so that adder fell out of the guard every adder is meant to be under | rule | open |
| O811 | inventory | An issue filling an indent holds Store, Department, Cost centre and Charged to read-only, so a draft whose indent was withdrawn, changed and approved again cannot be corrected on screen and every save of it is refused; its 'Fills' label shows the indent's quantity in the indent's unit beside the outstanding quantity in the stocking unit, neither named (frontend/src/modules/stores/StoreIssueForm.tsx) | minor | open |
| O812 | inventory | The lot screen (frontend/src/modules/stores/LotForm.tsx) has no panel for GET /api/manufacturing/lot-trace/<id>/doffs/ (manufacturing/views.py doffs). Opening a fabric roll's lot shows what it was made from and who holds it, but not which tape doffs were on its loom while it was woven, though the API returns them. Wanted: a panel "Tape on its loom while it was woven" (inventory.view_lot like the other lot-trace panels, rows data.doffs; columns doff, side, kg, loaded_at) | minor | open |
| O813 | manufacturing | counters.py post_reading/output gives a reading's whole movement since the previous reading to the run on the machine when the reading arrives (run_on at read_at, the time the server received it). A loom changed over from WO-A to WO-B between two readings gives WO-B every pick WO-A wove in between. A bridge that buffers through a network outage posts hours of WO-A's picks to whichever run is on the loom when it reconnects | minor | open |
| O814 | manufacturing | Decision for the owner: the L25 brief says counter readings are "turned into output on the running run", but counters.py only counts them beside what was weighed (counted_for) and never books them. A loom's output is still only the rolls weighed and booked. Confirm counted-only, or say what the counters should book | rule | open |
| O815 | manufacturing | targets.py stage_of reads the entry's machine's section, and that section's stage, as they stand now. A loom moved to another section, or a section given a stage after its output was booked, re-files past days in daily_against_target and stage_wastage under the new section and that stage's norm. The norm figures are kept on the run (c099fb6e), but which stage applies is not. It was left this way on purpose, as correcting a classification; the owner says whether a move should re-file the past | minor | open |
| O816 | manufacturing | targets.py daily_against_target keys output booked with no shift as (machine, None) and gives it no target, while every active shift of that targeted machine gets an empty row. The office entry screen leaves shift optional, and attribution finds none when there is no roll, doff or bag count. A machine that made its whole target then reads 0% on each shift, beside a row with no target that holds its output | minor | open |
| O817 | manufacturing | targets.py ProductionTarget.save refuses an edit, and DatedRate.delete refuses deleting a target in force, but a new target dated in the past is accepted. One entered today from 1 November quietly re-reads every day since in daily_against_target, though SUPERSEDE_WORDS says a target is what each day was read against (mistake 1: the backdated insert does what the refused edit would). Refuse valid_from before today (correction_date), or say that the report reads targets as they stand | rule | open |
| O818 | manufacturing | A run is not closed until each step that ran has its photos (photo_checks.checks_owed), but a photo can only be taken at a station (station_views.photo_check), for the run run_on() picks. Two released runs on one weaving bank, neither naming the loom, make run_on refuse: neither run's photo can be taken, and neither run closes until a loom is assigned. There is no office path to take or waive a photo: PhotoCheckForm only views and voids, and RecordScreen has no file field | rule | open |
| O819 | manufacturing | photo_checks.check_photographable is asked only when a routing step is saved and when a run is released. If a machine is moved to another section, or taken off its station in the admin, after a run was released with photo checks there, that run owes photos nobody can take and can never close | rule | open |
| O820 | manufacturing | job_view._came_off shows max(time-booked quantity, step-screen count) for a step. If 600 are booked on time bookings and 400 counted on the step screen for different work, the view shows 600 came off, not 1,000. One flow can be recorded two ways, and nothing says which one counts | minor | open |
| O821 | manufacturing | WorkOrder.release (manufacturing/orders.py) never calls sales.artwork.refuse_unapproved_artwork, whose docstring calls it the gate "for whatever releases a production order for a printed bag". A printed bag whose artwork v2 was sent to the customer and not approved is released and printed (mistake 1). Wanted: release calls it with the sales order's customer, or None for a stock run; test that v2 sent but not approved refuses the release, and approved releases | rule | open |
| O822 | manufacturing, sales | A print design's approval is kept in two places: tooling.PrintDesign.approved_on/approved_by, which readiness() and planning read, and sales.Artwork's versions, which the artwork gate reads. A design approved on PrintDesign while the customer's v2 still waits on sales' artwork reads as ready to print. Wanted: PrintDesign.artwork as an FK to sales.Artwork, with its approval read from the latest version and its own fields retired | rule | open |
| O823 | manufacturing | Decision for the owner: Sales Rep and Sales Manager cannot read the WIP and sales-order job view (/api/manufacturing/work-orders/open-jobs/ needs manufacturing.view_workorder), so the sales desk cannot see where a customer's order is on the floor. If they should, setup_roles adds view("manufacturing", "workorder") to both roles | rule | open |
| O824 | purchasing | Decision for the owner: does a blanket agreement absorb its call-offs' receiving tolerance? PurchaseOrderLine.volume_called_off counts each call-off's quantity, not what arrived, so call-offs for the whole 100 MT, each received 0.5% over, draw 100.5 MT on a 100 MT agreement. If it should not: volume_called_off returns max(quantity, received), and a call-off line's most_receivable is capped at what the agreement has left, taken under the agreement's lock when the receipt posts (a lock-order change) | rule | open |
| O825 | purchasing | models.py _scorecard values a foreign order at currency.rate_on(order_date) as the rate table stands now, because a purchase order keeps no rate of its own. Correcting the USD rate for 3 March changes the value figures of every past scorecard for orders of that day (mistake 4). Wanted: the order keeps its exchange rate when it is confirmed | minor | open |
| O826 | purchasing | models.py PurchaseOrderLine._write_down_the_tolerance re-reads the tolerance only when a line's item changes. A draft order moved from a vendor who agreed 2% to one who agreed 0.5% keeps 2% on each line, so 10,000 kg may be received up to 10,200 from a supplier who agreed 10,050 (correct:pur probe VendorChangedOnADraft) | rule | open |
| O827 | purchasing | A draft receipt on a truck weighed for two orders is stuck once its order is cancelled after the other order's receipt has posted. Posting is refused (order cancelled), and deleting it or taking it off the truck is refused by GoodsReceipt._keep_the_trucks_split, whose message says "post this receipt as it stands". PurchaseOrder.refused_cancelling does not refuse an order whose draft receipt sits on a split truck (probe OneOfTheTruckOnACancelledOrder) | rule | open |
| O828 | purchasing | draw_consignment (purchasing/models.py) has no reverse. Drawing 500 kg in error from a vendor's consignment bay raises an order and a bill, and the only way back is a receipt return plus a debit note. That sends the goods to the vendor instead of putting them back on consignment in the bay where they still sit | rule | open |
| O829 | purchasing | pending_lines.pending_order_lines matches ?warehouse= against the line's own warehouse exactly. A line that names no warehouse and is received at the default warehouse is left out of that warehouse's list; every other reader uses Warehouse.named_or_defaulted | minor | open |
| O830 | purchasing | The reorder screen and the night's requisition note (purchasing/models.py reorder rows, "on_hand") show On hand as available_at(), which is net of reservations, beside Committed, while projected() uses on_hand_at(). Reserved stock is taken off twice on screen, so On hand + On order + Requisitioned - Committed does not add up to the Projected shown | minor | open |
| O831 | purchasing | The Debit note button on BillForm.tsx debits only the whole bill and posts at once. A partial debit of a freight bill that names some of its deliveries (debit_note with quantities and take_back) can only be made over the API, and the "Deliveries taken back" panel works only on a draft debit note, which no screen creates | minor | open |
| O832 | purchasing | freight.carry and unbilled_freight never check the sales order's freight terms. A delivery sent ex-works or to-pay, where the customer pays the transporter, is offered in the bill's picker and can be carried on the transporter's bill, so the plant pays the freight too. apps.sales.freight.borne_by_the_plant gives this answer, and nothing calls it | rule | open |
| O833 | purchasing | 194H TDS deducted on sales.BrokerBill reaches no challan, no 26Q and no deposit check: TdsChallan.pay, tds_return and tds_deposited (purchasing/tds.py) read only purchasing's deductions. With 440.00 of broker TDS on the books, the quarter's 26Q lists no 194H row and TDS payable holds 440.00 that no challan clears (correct:sal probe K). sales.brokers.broker_tds_rows is ready to read; the change (BrokerBillDeposit) is written out in reports/w2-sal-fix.md | statutory | open |
| O834 | sales | SalesOrderLine.invoice_limit returns max(quantity, shipped) unless the line is closed short, though quantity_open treats a line met within its under-delivery tolerance as done. Example: 10,000 kg at 2% under, 9,850 shipped. Nothing more is owed, yet an order on the ordered policy can be billed for 10,000 (150 kg that will never ship), and on the delivered policy the line reads 150 uninvoiced for ever. Purchasing fixed the same gap in 49977bed (is_met); share one helper (mistake 5: delivery and receiving tolerance are two copies of one rule) | books | open |
| O835 | sales | The freight_charge__isnull filter on DeliveryViewSet (sales/views.py:694) has meant "ever charged" since purchasing 0108 made FreightDelivery.delivery a ForeignKey. A delivery charged in error and taken back by a debit note still reads as charged, and =false lists a delivery charged twice once per charge. No screen uses it: drop it, or add .distinct() and filter through purchasing.freight.standing | minor | open |
| O836 | sales | A customer return credited by hand from its invoice can be replaced too. Delivery.is_credited and draft_replacement read the credit notes that name the return (Invoice.settles_return), which only create_return's own notes set, and the invoice's credit_note action accepts no settles_return. A return taken back without credit, then credited by AR from the invoice, reads not credited and can be replaced, so the customer keeps both the credit and the goods | rule | open |
| O837 | sales | pending_orders.pending_order_lines runs about three queries per open line (quantity_open, quantity_shipped, quantity_invoiced) with no prefetch, unlike purchasing's pending_lines. Fine at hundreds of lines, slow at a few thousand | minor | open |
| O838 | sales, purchasing | ?as_of= on the pending-orders and pending-lines reports (sales/pending_orders.py, purchasing/pending_lines.py) moves only the day lateness is counted to. The lines and their delivered, received, invoiced and billed figures are as they stand now, and orders placed after that day are listed, under a workbook heading "Pending ... as of <day>" | minor | open |
| O839 | sales, purchasing | Both pending reports write their own workbook through apps/accounting/xlsx.py, whose _cell writes every Decimal in the money style: 1,000 kg shows as 1,000.00, and a four-place quantity shows only two places. The shared export (web/export.py through apps/core/xlsx.py) writes each figure at its own places, and PendingOrders.tsx and the purchasing pending-lines screen could use it | minor | open |
| O840 | sales | A line's invoice_policy and shipping_policy (L22) can be set over the API, but no screen sets them per line: OrderForm.tsx shows Ships read-only, so on screen a line is billed and shipped only as its item's terms say | minor | open |
| O841 | sales | A reprinted tax invoice prints today's logo. issued_particulars freezes the supplier block without the logo, and render_invoice_pdf passes none, so render_document draws company.logo_id as it stands. Upload logo A, post and print; upload logo B; the reprint draws B. The fix is written out in reports/w2-plat-fix.md (F6): the logo kept in particulars["supplier"] and passed as logo= | rule | open |
| O842 | sales | Quotation._convert_to_order confirms the order unconditionally. With stage 1 Sales Manager and stage 2 AR Manager from 5,00,000.00, a 6,00,000.00 quotation accepted with approve_as a Sales Manager gets stage 1, then confirm() refuses for stage 2, so the whole acceptance is refused and no AR Manager ever has an order to approve. Wanted: leave the order a draft awaiting its stage (reports/w2-plat-fix.md, F3 sales half) | rule | open |
| O843 | sales | Decision for the owner: SalesOrder.margin_percent and cost_total leave out broker commission, so an order at 12% gross margin that pays a broker 10% clears a 10% margin floor. Should the commission count against the floor? | rule | open |
| O844 | sales | brokers.accrue returns nothing for a sales debit note (invoice.debits_id), though a credit note takes commission back. A price raised by a 10,000.00 debit note on an order paying 2% brokerage accrues no 200.00 | books | open |
| O845 | sales | samples.book_to_samples moves cost only from the delivery's own journal entry. A drop-shipped sample delivery has none, because the vendor's receipt charged cost of sales, so its cost stays in cost of sales instead of going to samples | books | open |
| O846 | sales | A registered broker's invoice carries GST, but BrokerBill (sales/brokers.py) posts the commission with no input tax. The GST the broker charged is neither taken as ITC nor owed to the broker | statutory | open |
| O847 | sales | Freight billed on the invoice with goods at two GST rates takes the rate of the principal goods line, the largest by value (sales/freight.py principal_line). The tax adviser to confirm whether a mixed supply should apportion it instead | statutory | open |
| O848 | gst | Input tax on goods given away as free samples is blocked (s.17(5)(h)), but nothing reverses it. sales/samples.py books the cost to samples, and gst/reversals.py CreditReversal reverses only a bill's credit, so GSTR-3B 4(B)(1) shows nothing for samples sent free. Needs the GST owner | statutory | open |
| O849 | sales | A free sample leaves on the delivery challan alone, and the challan (sales/documents.py) does not say the goods go free. A challan for goods sent free (rule 55) should say so; the tax adviser to confirm the wording | statutory | open |
| O850 | sales | TenderForm.tsx offers "Take back the order" whenever the tender has an order, but Tender.take_back_what_it_made refuses unless that order is a draft, so on a confirmed order the button always fails | minor | open |
| O851 | sales | Delivery._returns_bay accepts as into any active warehouse nobody picks from. Over the API, returned company stock can be put in transit, out for repair, a consignment vendor's bay or a customer's held bay, which the stock rules treat as someone else's goods; the screen offers only quarantine bays. Accept only an inspection bay | rule | open |
| O852 | sales | refuse_two_agreed_prices compares currency_id exactly. A rate contract with no currency (what Tender.make_rate_contract creates) and one in INR can carry the same item over overlapping windows; applicable_price_lists offers both to an INR order, and whichever has the later valid_from sets the price | rule | open |
| O853 | accounting | trade_terms.FreightTerms has no PAID, so sales keeps its own SalesFreightTerms (ex works, FOR, to pay, paid): two lists of one set of terms, so a term added to one is missing from the other. Add PAID to FreightTerms (choices only, no migration) and drop the copy | minor | open |
| O854 | core | PartyRole has no broker role: a broker is any party with the vendor role (sales/brokers.py settle_the_orders_broker requires VENDOR), so brokers cannot be listed apart from suppliers, and any supplier can be picked as an order's broker | minor | open |
| O855 | web | web/export.py workbook checks that the person may read the named list with its filters, then writes the rows the browser sent without comparing them with that list. A POST naming /api/sales/invoices/ with typed-in rows produces a workbook whose About sheet says "Read from /api/sales/invoices/" and "Downloaded by" for figures the server never produced | rule | open |
| O856 | core | notifications.notify with a key reads for an unread notification, then creates one, with no lock and no unique constraint, so two calls at once for one person and key each create one. Only the morning checks use keys today | race | open |
| O857 | core | A keyed notification marked unread again (DELETE .../read/) beside a newer unread one under the same key leaves two unread under that key. notify() updates only the newest, so the older one keeps a stale count | minor | open |
| O858 | core | Read notifications are never pruned: each morning's read check leaves its row and the next morning's is new, about one row per check per person per day. Nothing in schedule.py removes them | minor | open |
| O859 | web | Notifications.tsx reads the newest 200 with no paging (page_size 200), so after about six weeks of daily checks older notifications cannot be reached | minor | open |
| O860 | core | second_factor.check returns False both for a wrong code and for a right code reused within its thirty seconds, so the sign-in history records a replayed code as "Wrong code" (sign_ins.WRONG_CODE) instead of a code already used | minor | open |
| O861 | web | The Hindi catalogue (lib/i18n.ts, lib/i18n.hi.ts) covers only the shell and shared views: no module screen (frontend/src/modules/*) calls t(), so a person who chose Hindi sees every form and list in English | minor | open |
| O862 | web | Per-screen help exists only for the Settings screens: all 36 help entries in frontend/src/app/registry.ts are in the Settings area, so every other screen shows the generic list help | minor | open |
| O863 | web | The sales and purchasing order screens (modules/sales/OrderForm.tsx, modules/purchasing/OrderForm.tsx) show "Approved" after Approve even when only one of several stages was given and the order still waits for the next role. Read the status in the answer and say the next stage awaits its role | minor | open |
| O864 | core | rules_api.ApprovalStageSerializer counts each stage's approvals with one query per row (source "approvals.count"), so the approval stages list runs one query per stage | minor | open |
| O865 | web | web/bulk.py runs up to 200 rows as 200 PATCHes in one request, each in its own transaction, with no progress shown. If the server's timeout cuts the request off, the first rows are changed and the person is not told which | minor | open |
| O866 | core | rules.check does not ask, when a follow-up rule naming a login (follow_up_login) is saved, whether that login may open the kind the rule watches: refused_for_its_people asks only about the maker and a notified role. FollowUp.save then refuses it on every run, recorded as refused, with no warning when the rule was set up | minor | open |
| O867 | web | checks.tell only updates a check's notification while it is unread. When morning_checks runs twice in one day (a retry, or by hand), anyone who already read "Invoices overdue: 4" gets it again as a new unread notification (w2-plat probe P8). Escalations guard against re-runs (Inspection.escalated_on); notifications do not | rule | open |
| O868 | core | A rule keeps acting after its maker loses the rights checked when it was saved, because refused_for_its_people runs only in Rule.save. A rule that sets a lead field goes on setting it after its maker loses sales.change_lead | rule | open |
| O869 | core | RuleViewSet lists every rule, conditions included, to whoever holds core.view_rule; only rule runs are filtered by kind (RuleRunViewSet.get_queryset). A reader who may not read a kind sees the condition values of rules on it | minor | open |
| O870 | core | ChangesWithinItsApproval re-asks the policy and the approval stages only when lines or their taxes change. A confirmed order's header change that moves its base-currency total (on a USD order, its date and so its exchange rate) is asked neither, so it can cross a stage's amount unapproved (seen in code by the w2-plat correction, not probed) | rule | open |
| O871 | core | An order confirmed before a stage from an amount was set up, and over that amount, now reads "Awaiting approval": stage_reasons applies the stage to it and it has no approved_at, so approval_status is PENDING (approvals.py approval_status, approval_stages.standing). Only the status and the approval panel read wrong; confirmation already happened | minor | open |
| O872 | web | frontend/src/forms/WarehouseChoice.tsx: after Confirm calls go(chosen), asking is never set back to false, so the choice stays open on a screen that stays put. The purchasing OrderForm's "Send components" remounts it with a key to hide this; call setAsking(false) after go() | minor | open |
| O873 | core | apps/core/schedule.py JOBS has no reorder_nightly entry, so the nightly requisition for items fallen to their reorder point (purchasing raise_nightly_reorder) runs only by hand or from cron. Add Job("reorder_nightly", 02:00, ...) after plan_nightly and a core test that JOBS lists it, then restore "Run by the scheduler" in the command's docstring | rule | open |
| O874 | manufacturing, purchasing, sales | Wave 2's new locks are not proved on PostgreSQL; apps/e2e/tests_races.py has no race() for them. Purchasing: two raise_nightly_reorder runs at once on one short rule must leave one requisition (lock_rows on the rules). Manufacturing: post_reading and reset (machine lock), a re-engraving (tool lock), ProductionTarget.save (section lock), take_photo against a close or a void, a fault taken up against declined, propose_from_run twice. Sales: the tender, EMD, broker-bill and artwork-decision locks | race | open |
| O875 | web (demo) | load_demo calls demo_mfg before any run is released, so readings posted there would count for no run and the demo shows no counter readings (L25). It needs a second demo_mfg call after the runs are released, one more line in load_demo | minor | open |
| O876 | web (demo) | The demo shows no rate contract, because TheTradingListsShowTheDemoTests.test_the_dealers_list_is_kept_and_is_nobodys_default expects the dealers' list to be the only price list. Changing it to read only the lists with no customer lets demo_sal add RC-SAHY (customer C-SAHY, INR, SACK-CEM50 at 9.70) and a 20,000 draft order priced on it | minor | open |
| O877 | web (demo) | Nobody in the demo can pick up its two shared views: "Posted invoices" is shared with AR Manager and "Bills to post" with Controller (web/demo_plat.py), and Rohit and Anita, who made them, are the only people in those roles | minor | open |
| O878 | purchasing | models.py _scorecard values a foreign order line at `asked[key] or first_rate.get(...) or Decimal("1")`: with no rate on the order's day and no posted receipt, a USD line is weighed at 1, so USD 500 counts as 500 rupees beside rupee lines in every value-weighted rate (fill, on time, days late). Seen fixing the scorecard's browser test on 26 December. O825's fix (the order keeps its rate when it is confirmed) closes it too; until then the line should be left out and said, not guessed | minor | open |
| O880 | core (migrations) | What the squash of 2026 (O879) did not change: a database built from the migration history still takes most of an hour, so the mig lane is shorter only by the step tests the squash removed. The cost is per operation, not per file: Django clones the project state and re-renders the related models for each one, and the fresh history is 21 migrations but 1,389 operations (manufacturing 0001 311, accounting 0002_links 210, sales 0001 167), against 605 migrations and 2,197 operations before. Built from nothing under load 12 to 26: PostgreSQL with two roles 2,683.5 and 4,701.7 seconds before, 1,795.5 and 2,922.5 after; SQLite 4,988 before, 3,178 after: about a third less, not the minutes O879 hoped for. The lane still builds the history at least three times (SQLite for core and for web, the PostgreSQL test database, and the fresh build), and each migration written since the squash brings back its step test, which undoes and redoes what follows it. Options for the owner: lanes that need no history keep TEST MIGRATE=False (scripts/gate/fastsettings.py, as the fast lanes do) and only the fresh build reads it; skip web's SQLite run, whose two tagged tests are PostgreSQL's; fewer, larger operations in the fresh history (constraints and indexes inside CreateModel, fewer _links AddFields); another squash once the post-squash step tests grow. Seen in the squash review (R6), 27 December | minor | open |

Upgrade notes, true of data made before the 8 October fixes:
- Landed cost allocated before the stores fix releases to cost of sales, and old inventory differences stay where they were.
- A pay run calculated with handed-in hours before hr migration 0020 is refused at post until it is calculated again.
- A void made before manufacturing migration 0079 keeps its gap between shelf and ledger, and nothing records it.
- A material issue line posted before manufacturing migration 0080 has no `posted_value`; its return and void work from its rate times its quantity, as it was booked then.
- A landed-cost allocation made before purchasing migration 0059 releases through its one `stock_movement`; a clearance out of inspection made before 0059 recorded no movement, so under FIFO freight landed on its goods goes to cost of sales.
- A run operation given a machine before manufacturing migration 0091 records no minutes on that machine. It earns, and its traveller prints, its planned minutes until it is given a machine again.
- A time booking posted before manufacturing migration 0092 has no `ideal_minutes`. Its performance is measured at the operation's rate, as it was then.
- A delivery posted before sales migration 0085 is tied to no invoice: an invoice of such deliveries on two trucks takes one e-way bill with the transport typed until each delivery is tied on its page (no backfill). An invoice posted before it keeps no delivery state or port; one sent to a site with no state is listed by go_live_check and the morning checks until its delivery state is recorded.

## Decisions taken for the owner, confirmed on 2026-10-05

15. **A drop-ship is awaited until it is received, cancelled or closed
    short.** Its customer line is not shipped from the shelf, held in
    stock, or planned by MRP meanwhile. If goods go back to the vendor
    and will not be replaced, close the purchase line short; the shelf
    then owes the customer and holds stock for them again.
16. **A payment settles only documents booked to the same control
    account and currency.** A receipt recorded against revenue (a cash
    sale) cannot be applied to an invoice; record it against the
    receivable.
17. **Leave is decided by the employee's manager (or one above, or
    their department's), or by HR, always as themselves and never their
    own** (confirmed by the owner, 2026-10-05). It is asked and decided
    on the Leave screen (People). HR Admin holds
    `hr.decide_any_leaverequest` and may decide anyone's, a manager's
    team included; a Line Manager decides and reads only their reports'.
    HR Admin and Payroll Officer read everyone's. Logins must be linked
    to employees (the employee record's `user`, or the employees import)
    before any of this works for them: an unlinked login sees no leave.
18. **A purchase line can now be closed short**, like a sales line: the
    rest is no longer expected, planned as supply or awaited by a
    customer on a drop-ship. Refused while more is billed than received
    (raise a debit note first).
19. **GST on an advance is charged on job-work orders only**, at the
    order's tax (an order whose lines bear different taxes takes no
    single advance), and reversed when the advance is drawn down or given
    back; the last of it takes exactly what is left. An advance received
    and invoiced in the same month appears in neither 11A nor 11B. Part
    of an advance whose amount the tax rounding cannot reach to the
    paisa is refused, naming the amounts either side. Advances paid *to*
    vendors carry no tax here: credit on them waits for the vendor's
    invoice.

20. **Decided by the owner on 9 October 2026:**
   - A pay run may be posted ahead of its pay date. It is voided on its
     own pay date, or on any day after it that has come
     (`correction_date`).
   - Freight on goods issued to production goes to production cost (O48).
   - A leaver's overpayment beyond what the final run may take back is a
     receivable from the former employee (O28).
   - A partial return across route steps takes goods from the earliest
     step first.
   - Disposing of an asset reverses a closed month's depreciation charge
     on the disposal date: intended.
   - A dated correction stamps its stock movement when it is made and
     dates only its journal entry. The replays price movements in the
     order they were written, so a stock value asked for a day between
     the two differs from the ledger by the correction.
   - A held lot (on hold, rejected or quarantined) may be transferred,
     for example to a rejects store. Release checks guard what consumes
     or ships a lot, not where it is kept (was O114).
   - Place of supply for goods: the ship-to when the goods are delivered
     to the buyer at one of its own addresses; the buyer's principal
     place of business when delivered to a third party on the buyer's
     direction (O60). The tax adviser to confirm.
21. **Decided by the owner on 10 October 2026:**
   - Giving a login a role its keeper does not hold takes two people:
     the keeper proposes, and a holder of that role (or a superuser)
     confirms. Taking access away takes one. Nobody changes their own
     login's roles (O142).
   - Whoever made or changed a document cannot approve it, including
     someone who keyed in a requisition for a person without a login
     (O85).
22. **Decided by the owner on 13 and 14 October 2026:**
   - Assemblies a subcontractor sends back, made from a batch quality
     held after it was sent, are received and held (O135, O148): the
     receipt is recorded, the assemblies take the batch's hold, and
     quality decides (rework, scrap, return, or accept on concession).
     The processing charge is owed either way.
   - A failed reading under an advisory plan is not rejected by the
     system. The batch waits as "awaiting decision", with a stronger
     warning. The Quality Manager owns the decision; the Production
     Supervisor and the Stores Manager are told. Left undecided past the
     next working day, it goes to the administrator. The first decision
     stands; whoever recorded the reading cannot make it. The choices:
     use as is (a concession they sign), rework, or reject. Each is told
     by a to-do on their list, and by mail where mail is set up.

23. **Decided by the owner on 14 October 2026:**
   - A failure under a mandatory plan at the machines (doff, film roll,
     bag bundle) waits for the Quality Manager too, as decision 22 has an
     advisory one wait: no supervisor concedes it on the spot (O204;
     done in g21, lamination, print and coating included; the PIN and
     reason are kept as the floor's note).
   - A recall: a batch rejected after lots were made from it holds what is
     still in stock of those lots, and the Quality Manager is told. Stock
     lists keep showing them, with a column saying why each is held (O207;
     done in g21: the recall follows re-batches, subcontract assemblies
     and production runs, four levels deep, and names what it did not
     follow).
   - Unit prices keep two places; a price converted from another currency
     is rounded to the paisa per unit (O208). Not to change.
24. **Decided for the owner on 11 November 2026, by the integrator, to
    confirm or overturn:**
   - An open invoice or bill brought in from the old system dated on or
     before the books' opening day is an opening balance; one dated after
     it is refused, since it is no part of that day's position and is
     entered as a document of its own (O541; done in g38).
   - An export of goods names the Indian port, ICD or CFS it leaves
     through, with its PIN and state, before the invoice posts; the
     invoice keeps it as a fact and the e-way bill and the e-invoice
     ship-to read it (O545; done in g38).
## Later items

Tracked here until done; each moves to "Known limits" with what it does
not cover, or is deleted with the commit that finishes it.

- ~~L1 GST on advances received for job work~~ — done; see item 19.
- ~~L2 Refunding part of a customer deposit~~ — done: a deposit is
  credited back by any amount up to what is left (and a vendor
  prepayment debited back the same way), from the invoice or bill
  screen or `{"amount": "90.00"}` on the credit or debit note action.
- ~~L3 Link a login to an employee~~ — done, for leave; see items 6 and 17.
- ~~L4 Import from files (CSV)~~ — done; see item 2 for what it has
  not been tried on.
- ~~L5 An item's costing method and tracking fixed once its stock has
  moved~~ — done: both are fixed as its unit is, over the API, the
  admin and code alike (the costing method by O330, tracking in g39);
  the refusal says to make a new item kept as meant and move the stock
  to it by a stock adjustment, each batch named. A product refuses
  either while a variant has moved. Test fixtures make an item tracked
  before its stock is placed, its opening stock in a named batch, and
  `audit_invariants` reports code that sets either by a queryset update.
- ~~L6 A second role for a party already made~~ — done: given on the
  party's page (`parties/<id>/roles/`), asked as making the party is
  asked; a rep claims no vendor, and a role a document names stays.
34. **The CRM is the rep's own notebook, kept here.** Nothing reads
    mail or WhatsApp; a call is logged by hand. A lead converts to a
    customer only by the rep's hand, and a lead is one company, so two
    reps writing the same enquiry down make two leads. An
    opportunity's chance is its stage's figure (10, 30, 60) unless the
    rep types one, and the pipeline's weighted value is only as honest
    as those. A rep sees their own and the leads nobody owns; the
    manager sees all.
35. **A record's history is the API's.** Every page shows who made the
    record, which fields were changed, each action taken (posted,
    voided, sent to whom) and when, as the office application did them.
    A change made in the Django admin or by a script leaves only
    `updated_by` and `updated_at` on the record and no line in its
    history; a mail shown as sent went to the mail server, which is not
    the same as being read.
36. **A cost centre is stamped when a line posts, and only where
    something named it.** A bill line's centre, a department's on its
    wages, a hand journal's as typed. Stock postings, the work order's
    conversion, depreciation and tax carry none and read as
    unallocated on the costs-by-centre report rather than being spread
    by a rule nobody agreed. The report foots to the profit and loss
    account's expenses, so the unallocated figure is the honest size of
    what the plant has not yet said who spent.
37. **A budget line without a centre is the account's whole, and a
    recurring journal runs only when something runs it.** The budget
    report counts centred spend inside an uncentred line, so a budget
    with both an account line and a centre line of the same account
    reads the centre twice; it lists what posted under no line as
    unbudgeted rather than spreading it. Recurring entries are taken by
    `generate_recurring` (cron, with the morning checks) or by hand from
    the screen; until it runs, the inbox counts them as due, and a
    schedule that cannot run (unbalanced, dated into a closed month) is
    named in the command's output and the screen's, and skipped, not
    forced. A bank file whose rows match lines already on the statement
    is passed over row by row, so a file re-exported after the bank
    reworded a narration adds that row again: check the difference the
    import reports against the closing balance.
38. **An import is one person's and one file's.** Everything made while a
    file is kept is stamped as made by whoever kept it, through a save
    signal that holds for the length of the run, so a second file kept
    in the same server process at the same instant would carry the same
    name (gunicorn's workers take one request at a time, so it does not
    happen there). An asset brought in carries the old system's
    depreciation as an opening figure on the asset, with no journal of
    its own: the opening balances hold that side, and if they do not,
    the register and the ledger disagree by exactly that figure. Cut
    over at a month end, or the go-live month is charged in full here.
39. **The PF and ESI files read the posted slip, and what they cannot
    name stops them.** A component is a statutory line only when it is
    marked as one; an unmarked PF component leaves everyone out of the
    ECR with no complaint, so check the first month's file against the
    old system's. Where the plant keeps one employer PF component, the
    pension share is 8.33% of pension wages (capped at 15,000) and the
    EPF share is the rest; a plant that splits them keeps a named EPS
    component instead. The ECR layout is EPFO's eleven-field text file
    and the ESI file the portal's six-column template; a change on either
    portal is a change here.
40. **The health checks prove the base currency and say so for the
    rest.** A control account is matched against its open documents at
    the ledger's own figures, which is exact for documents booked at a
    rate of one. An open invoice or payment in another currency clears
    its account at its own rate, allocation by allocation, each rounded,
    so the account cannot be re-derived from the documents to the paisa;
    such an account reads "not proved" rather than "agrees" or "does
    not", and is checked by hand at the month end. The stock and trial
    balance probes replay the whole ledger: on a year of data they take
    seconds, so the inbox keeps their answer for ten minutes and the
    Health screen's "Check again" runs them live. A failure the
    middleware records goes into the database that may itself be what
    failed; then the log line carries "not recorded" and the mail (with
    `DJANGO_ADMINS`) still goes, the reference shown to the person
    saying so. That mail is Django's own error report: the traceback
    with the request's headers and cookies, passwords and tokens
    blanked, the session cookie not. It goes over the company's mail
    server to the people who keep the system, and to nobody else.
41. **The 2B match reads numbers the way a clerk types them.** A
    supplier's INV/2026-27/0012 and the clerk's INV-2026-27-12 are one
    number here (letters and digit runs, separators and leading zeros
    dropped); GSTN compares exactly, so a bill matched here can still be
    the portal's mismatch, and the figures beside it are what decide.
    A number that matches nothing falls back to the same supplier's
    document of the same day for the same value. Composition and SEZ
    suppliers' bills are outside the 2B's supplier tables and are said
    to be, not matched; ISD, import and e-commerce tables of the file
    are counted and not read. Nothing here changes GSTR-3B: 4(A)(5)
    stays what the books booked, and the waiting figure is what the
    officer holds back by hand until the supplier files.
42. **A custom field is a column on the record and nothing more.** Its
    values live in the record's own `extra` and no posting, ledger,
    stock figure, report, filter or printed paper reads them, which is
    what keeps a keeper's field from moving a number; it also means a
    field that should drive something (a customer's credit hold, an
    item's tax) is a developer's field, not a custom one. "Required"
    holds for what the office types; the system's own saves (an import,
    a posting, a renumbering) never fail on a custom field, so a record
    the system made can be missing one until somebody opens it. A field
    switched off keeps its values unseen; a key never changes, so a
    misspelt one is switched off and made again. Lists export a record's
    own columns, not yet its custom ones.
43. **A target is read against the rep an invoice carries, and a
    team against its reps as they stand.** An invoice takes the
    customer's rep when it is made and keeps it, so moving a customer to
    another rep moves no past sale; but a rep moved to another team
    takes every past invoice to the new team's number, since a team's
    actual is the sum of its members' today. Set the team before the
    period starts, or read the month's report before the move. A target
    reads each invoice in rupees at the rate it posted at; the Sales
    report still reads each invoice's own figures, so a dollar
    customer's row there is in dollars and its total mixes the two.
44. **A request for quotation holds the need while it is out, and the
    scorecard counts every return.** A requisition line on a draft or
    issued request is not asked about again and is not on the To quote
    list until the request is awarded or cancelled: a draft nobody sends
    hides the need. And a return counts against the vendor whatever its
    reason, a wrong order of ours included.
45. **A pick list is planned one delivery at a time against the whole
    shelf.** The day's list merges what two deliveries take off one
    shelf and says when the sum is more than is there, but the lots and
    bins it names for the second delivery were chosen as if the first had
    not been picked. Where that matters (one batch nearly used up), post
    the first delivery before reading the route for the second.
46. **A change order applied is not undone.** It closes the old
    version's window the day before and makes the new one the default
    from its first day, and moves draft runs due from that day across;
    runs already released keep what they froze. A wrong change is put
    right by another change order, not by editing the versions back.
    And the run board reads what a run has done, so a run with time
    booked by mistake reads as running until the booking is corrected.
47. **A quality alert may close with no action; a complaint may not.**
    A roll scrapped on the spot needs a root cause written down and
    nothing else, so the alert does not insist on a corrective action
    the way a complaint does. The cost is that an alert closed on a root
    cause alone leaves nothing to verify later; the health board counts
    alerts open a fortnight, not alerts closed too easily.
48. **An expense claim is paid by a journal, not through payables.**
    The payment debits each line's expense account and credits the cash
    or bank account chosen, on the claim; nothing sits in a creditors
    control account, so a claim does not age and is not part of a
    payment run. Paid from the wrong account, it is reversed and paid
    again. And hiring an applicant makes a party whose code is the
    employee number given: pick it as the office numbers its people.
49. **A lead's score is a rule of thumb, read from its facts.** Where it
    came from, whether it can be reached, whether it said what it wants,
    what has been done about it, how long it has sat: points added and
    capped at 100, never stored, with the reasons beside the number. It
    orders a morning's calls; it does not know the customer. The points
    are in `Lead.score_reasons` to change as the plant learns what warms.
50. **Notes and follow-ups sit beside the CRM's calls and visits, not in
    place of them.** A lead or an opportunity keeps its own activities
    (sales.Activity: an owner who is a rep, read by lead scoring); every
    other record has notes and follow-ups (apps/core/chatter.py). A call
    logged on the customer's page is a follow-up there, not an activity
    the pipeline counts. *Do:* if the two are to be one, move the CRM's
    onto follow-ups and have scoring read those, in one change.
51. **Who may read a record is asked of its own screens' lists.** History,
    files, notes and follow-ups are shown only where the record is among
    those a screen serving its kind shows the login (apps/core/endpoints.py).
    A kind no screen serves is limited by its view permission alone, and
    so is the history of a record since deleted: a rep may read what
    happened to another rep's deleted order. *Do:* nothing unless a
    deleted record's history turns out to say more than its kind's.

The reach plan (owner, 14 October, from the Odoo 19 gap analysis): the
ERP is deep in what the plant decides and thin in what carries it to
people. After g21's go-live items, in this order:

- **L6 Documents that leave the building.** Every outgoing document
  prints (RFQ, purchase order, delivery challan, debit and credit notes,
  remittance advice), mails from its own screen, and keeps the mail in
  its history. Inbound mail lands on the record it answers (a reply to an
  order on the order; mail to a sales address as a lead).
- **L7 WhatsApp.** Invoices, reminders and order confirmations sent on
  WhatsApp through a business provider (the owner chooses which), the
  message kept on the record.
- **L8 Analysis,** what is left: an owner's dashboard of production, sales,
  cash, stock and quality, each figure opening the records behind it. Every
  list grouped, totalled and charted, Excel downloads and shared views were
  done in wave 2.
- **L9 Scanning in stores.** Item and bin barcodes (and GTIN where a
  customer asks), and receive, pick, issue, count and transfer by scan on
  a handheld, offline-tolerant.
- **L10 Rules the owner configures,** what is left: BOM change orders in
  stages (an approvable document). Automation rules and approvals in stages,
  set up on screens, were done in wave 2; a rule's condition cannot yet test
  a related record's values (the customer's state, say).
- ~~L11 The shop floor~~ — done: manufacturing/photo_checks.py (step instructions and photo checks, copied at
  release, taken on the station tablet, a run not closed without them), maintenance_requests.py (faults raised at
  the station, taken up as a job, declined or withdrawn), equipment.py (vendor, serial, warranty, papers).
- ~~L12 Security~~ — done: second factor, session limits, API keys (checked 23 December).
- **L13 CRM basics,** what is left: mail to a sales address as a lead,
  which waits on an inbound-mail hook (L6). Quotation templates, section and
  note lines, lead merge and activity planning were done in wave 2.
- **L14 Law as data everywhere.** One dated-parameter mechanism for every
  rate, ceiling, slab and threshold the law sets (g21 starts it in
  payroll and TCS); the next budget or notification is a data entry.
- **L15 Plastic-waste EPR,** if the tax adviser confirms the plant must
  register as a plastic-packaging producer under the Plastic Waste
  Management Rules: what it places on the market, what it recovers and
  recycles, and the returns on the CPCB portal; with recycled-content
  tracking for the recycling line.

Until the pilot, plant logic already ahead of Odoo (scheduling, quality
statistics, maintenance, costing) is not deepened further: defects only.

The plant's own practices (second pass, 14 October): what a woven-sack
plant in India runs on that neither Odoo nor this ERP has yet. (?) waits
on the owner's answer.

- ~~L16 Polymer bought against price circulars~~ — done in g25 round B:
  purchase rate contracts priced on a PriceIndex less a discount, the index
  kept on the order line; a back-dated circular drafts a supplementary bill
  or a debit note that lands on the window's receipts by quantity. Not
  covered: a note for only the kg kept (accountant to confirm, HANDOFF §2).
- ~~L17 Weighbridge~~ — done: inventory/gate.py Weighing, weight claims (checked 23 December).
- ~~L18 Gate register and gate passes~~ — done: inventory/gate.py GatePass (checked 23 December; O730 fixed 24 December).
- ~~L19 Post-dated cheques~~ — done: accounting/cheques.py, the register of cheques held, the morning's deposit reminder, bounce with the bank's charges.
- **L20 Export papers** (the plant exports; owner, 14 October). There
  already: export supply types on the e-invoice (EXPWP/EXPWOP), the LUT
  as a fiscal position, exports zero-rated in the returns. Missing: the
  shipping bill number and date and the port code on the invoice and in
  GSTR-1 table 6A, a packing list, the certificate of origin, export
  proceeds tracked to realisation (the eBRC, within the FEMA period), and
  an IGST refund claim where exports go with payment.
- ~~L21 Import purchases~~ — done in g25 round B: the bill of entry
  (number, date, port, customs rate, assessable value with rule 10(2)
  freight and insurance, BCD, SWS, IGST by line), duty landed on the goods
  and owed to the customs house as a bill, void and re-assessment, refused
  once its month's GSTR-3B is filed, IMPG matched on the 2B screen. The
  overseas supplier's payable stays at its bill's rate. Not covered: duty
  per line at each line's own rate (accountant to confirm). As first
  written: (the plant imports; owner, 14 October). There
  already: duty and the customs broker's bills landed on the goods
  (LandedCostApplication). Missing: the bill of entry as a document (its
  number, date, port, assessable value at the customs rate, basic customs
  duty, social welfare surcharge, IGST paid), the import IGST credit
  matched with GSTR-2B's IMPG table (read today but not matched), and
  the payable to the overseas supplier at its rate.
- ~~L22 Billing and shipping policy per item~~ — done in w2: sales/models.py ItemSalesTerms (bill ordered or
  delivered, ship complete or in parts), written onto each order line as it is made and kept there; enforced as
  the invoice is made and posts, and as the delivery ships.
- ~~L23 Landed cost by weight~~ — done in g25 round B: an allocation names
  its basis (value, quantity or kg: the weighed net, else the conversion),
  kept on the application; a line with no weight refuses it by name.
- ~~L24 Branch transfers~~ — not needed: the plant has no godowns in
  other states (owner, 14 October).
- **L25 Machine counters** read automatically (loom picks, extruder kg).
  The scale-bridge client is built (deploy/scale_bridge). The server side is built (manufacturing/counters.py:
  the Counter bridge login posts running totals, refused backwards, turned into metres and kg of the run on the
  machine and counted beside what was weighed; a supervisor's reset and void). Missing: the bridge client that
  reads a loom's or an extruder's counter and posts it.
- **L26 The recycling line:** granule lots with melt-flow and
  contamination tests, recycled content carried into tape recipes, the
  virgin-only customer rules extended to recycled input.
- **L27,** what is left: runs split and merged, with their quantities and costs carried. A BOM proposed from
  what a run used, as a change order the engineer applies or rejects, was done in wave 2.
- ~~L28 Incoming certificates of analysis~~ — done: quality/certificates.py and release (checked 23 December).
- ~~L29 BIS test plans and ISI marking records~~ — done: quality/bis.py (the licence and its products, the
  scheme of testing by lot, bags or days, tests due and overdue, the marking register refusing a lot whose tests
  are missing or failed, voided not edited, and the records a BIS inspection reads, with Excel).
- **L30 The annual accounts:** Schedule III balance sheet and P&L, cash
  flow statement, day book, GSTR-9 and 9C, past-year credit notes
  flagged after 30 November.
- **L31 E-invoice and e-way bill sent through a GST service provider,**
  not uploaded by hand.
- **L32 Year-end closing checklist and the tax-return lock.**
- **L33 Minimum wages** by schedule, zone and skill, with the
  twice-yearly dearness revision, checked against every wage.
- ~~L34 Full-and-final settlement and leave encashment~~ — done: hr/settlement.py, posted on one entry with
  leave encashed, notice pay either way, gratuity, advances, bonus so far and TDS on the whole, due two working
  days after leaving, paid against net pay, voided.
- ~~L35 The statutory registers~~ — done: hr/labour_registers.py (muster roll, wages and overtime registers read
  off attendance and posted runs; the day's, week's and quarter's hours held to the dated figures), the sandwich
  rule per policy, hr/compoff.py (earned by a day off worked or overtime taken off, spent as leave, voided); the
  biometric reader's file was already read (attendance.import_punches).
- **L36 Attachments in offsite storage,** with the backup (O221).
- **L37 Export incentives and duty-free imports** (not used yet; the
  owner plans to start soon, 14 October: build before the first claim): RoDTEP or duty drawback receivable on each shipping bill, and
  Advance Authorisation or EPCG licences with their export obligation
  tracked against the imports made under them.
