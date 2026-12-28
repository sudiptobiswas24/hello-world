# The pilot: in stages, before anything is switched off

Every flow in this system has been driven in a browser by tests, as each
role. None of that says whether the people at Deccan Polysacks can do
their day's work in it. The pilot finds that out while the old system
still carries the business, so a problem costs a day, not a month-end.

It runs in four stages, each starting only when the one before has
passed. Fourteen desks entering every flow twice a day for a fortnight
is more than a plant will keep up, and the first thing that needs
proving needs no desk at all: that the plant's own files go in.

| Stage | When | What it proves | Who is in it |
|---|---|---|---|
| 0 | before any person | the plant's own exports go through `import_csv`, and the opening position agrees with the old system's | the Controller and whoever runs the server |
| 1 | one week | the books: order to cash, purchase to pay, stock in and out, the month's GSTR-1 and 3B | Sales, Dispatch, Purchasing, Stores, Accounts, GST: two people each |
| 2 | the second week, only after Stage 1 passes | the plant: floor, production, quality, gate and weighbridge | Gate, Floor, Production, Quality, with Stores |
| 3 | one real payroll month, after Stage 2 passes | payroll beside the old system's, and each remaining flow done once | HR, Maintenance, Costing, and the rest |

Nothing is switched off at any stage. A stage that does not pass is
run again; the old system carries the business throughout.

## Before Stage 0: the equipment

Stage 2 runs the floor and the weighbridge as well as the office, so
the server sits in the plant, on the plant network: a cloud server
would stop weighing and the floor tablets whenever the internet did.
The floor row is not needed until Stage 2; everything else is needed
before Stage 0.

| What | Enough for this plant | Why |
|---|---|---|
| Server | 4 cores, 16 GB memory, 512 GB NVMe SSD; Ubuntu 24.04 (RUNBOOK.md) | 8 GB runs it; 16 leaves room for the nightly backup and years of data |
| UPS | 1 to 1.5 kVA, 20 minutes or more, with a USB link the server reads (NUT; RUNBOOK.md, "The UPS shuts the server down") so it shuts itself down after five minutes on battery | a disk that loses power mid-write is the one ordinary way to lose the database |
| Backup copy | a second disk or a small NAS, and a daily encrypted copy of `backups/` off the premises (RUNBOOK.md, "The copy off the premises, with rclone") | the nightly backup sits beside the database; fire, theft or a dead disk takes both |
| Network | a fixed address for the server; Wi-Fi that reaches every station, the dispatch bay and the gate | the tablets and the scale bridges find the server by that address |
| Floor | a tablet or PC at each station in the pilot; a PC beside each scale with a serial or USB-serial lead to its indicator (deploy/scale_bridge/RUNBOOK.md) | the scale posts its own weight; a person never types it |
| Printing | the printers the old system prints invoices, challans and labels on | printed documents are part of the pilot |

Two things only a person can keep, whatever is bought: a copy of
`ERP_FIELD_KEYS` off the machine and apart from the backups (without it
every login's second factor must be reset), and a weekly look that the
off-site copy arrived.

Install on the server (RUNBOOK.md, "First installation") and restore
nothing yet. Then pull the UPS's mains plug once and watch the server
shut itself down and come back healthy, and see the first night's
backup listed off the premises (`rclone lsl erpvault: --max-age 2d`).

## Before Stage 0: what the plant gathers

The files go in this order, each needing what is above it
(docs/IMPORT.md has their columns; Bring old records in shows the same
and checks a file before keeping it). The owner is who answers for the
file being right, not who types it. The blank files, with what each
most often gets wrong and the command that checks it, are in
docs/pilot_pack/.

| File | Owner | Note |
|---|---|---|
| parties | Accounts with Sales and Purchasing | each GSTIN checked on the portal |
| employees, then customer_reps | HR Admin, Sales | a login and its role for each pilot person |
| items | Stores with the Process Engineer | unit, HSN, stock class |
| tape, fabric, bag, film and liner specifications | Process Engineer | each builds its bill of materials |
| opening_stock | Stores Manager | counted, at the pilot's first day, per warehouse and batch |
| open_invoices, open_bills | AR Manager, AP Manager | one row per old document still open |
| opening_balances | Controller | every other balance; the trial balance must agree with the old one |
| open_sales_orders, open_purchase_orders | Sales, Purchasing | only what is still to deliver or receive |
| fixed_assets | Controller | with depreciation already taken |
| compensation | Payroll Officer | each employee's pay components |
| salary_tax_years | Payroll Officer | each person's regime, a previous employer's Form 12B, and at a mid-year go-live the old payroll's salary and tax for the year so far |
| tds_year_to_date | AP Manager, Controller | at a mid-year go-live only: each vendor's year so far under each TDS section, credited and how much of it untaxed |
| price_lists, vendor_prices | Sales, Purchasing | |
| shipment_history | Production Planner | two or three years of monthly shipments, for the forecast |

`accounts` comes before all of these when the old trial balance has
lines the seeded chart does not (docs/IMPORT.md, order 0): the
Controller's file.

## Stage 0: the plant's own files, before any person

The import has only ever seen files written for its tests. The old
system's exports will have their own column names, date shapes and
oddities (docs/RISKS.md, "Before the first real day", 2). Stage 0
finds them with nobody waiting at a desk.

On a **copy**: a scratch database on the server, or the laptop
installation (RUNBOOK.md, "Trying it on a laptop first"). Never the
database the pilot will use.

1. Fill the blank files from the old system's exports, as they stand
   on one chosen day.
2. Take them in the order docs/IMPORT.md gives: `accounts`, `parties`,
   `employees`, `customer_reps`, `items`, the specifications,
   `opening_stock`, `open_invoices`, `open_bills`, `opening_balances`,
   then the order book, `fixed_assets`, `compensation`, the prices and
   `shipment_history`.
3. Each file: the dry run first (it is the default, and keeps
   nothing). Every problem is listed as `row N, column: message`. Fix
   the file, not the database, and run it again until it reports its
   rows clean. Then run it with `--commit`, on the copy: the next
   file's dry run needs this one's records there.
4. `python manage.py go_live_check` until it reports no failure, and
   read its warnings aloud to whoever owns each.
5. Compare with the old system at the chosen day: receivables owed,
   payables owing, stock value, and the trial balance. The
   opening-balance account must hold the old system's equity; if it
   does not, something was left out (docs/IMPORT.md).
6. Throw the copy away and do all of it once more from nothing, every
   file in order, without stopping to fix one. That run is the
   rehearsal of the go-live morning.

**Passes when** the run in step 6 keeps every file with no refusal,
`go_live_check` reports no failure, and the three numbers and the
trial balance agree with the old system's at the chosen day.

**Who decides:** the Controller, who owns the opening balances.

**If it does not pass:** the owner of the refused file (the table
above) corrects it and Stage 0 is run again from a new copy. No person
is asked to enter anything until it passes.

## Stage 1: the books, one week

Six desks, two people each: the ones who will be asked when something
goes wrong later. Import into the pilot's database the old system's
records as they stand on the first day (the files Stage 0 proved,
taken out again that morning), employees and logins included, and
which rep carries each customer: a rep sees only their own. Run
`go_live_check` before the first person signs in.

Once, on the first morning, the Controller checks: the month's exchange rates; units, payment terms and taxes as the old system had them; document numbering, charge types and the manufacturing accounts as the old system had them; the TDS sections with this year's rates and thresholds, and each vendor's PAN and section; a login made for the new clerk with its role, and the leaver's deactivated (HR Admin).

Each desk enters **the same day's real work** in both systems, in
these flows and no others. No desk has more than five.

| Desk | Role to give them | Their flows this week |
|---|---|---|
| Sales | Sales Rep, AR Manager | order → delivery → invoice → money received; a credit note; aging; a new customer's delivery address and contact, on its page; a price list's breaks |
| Dispatch | Warehouse Staff | ship an order, choosing batches; a customer return; the transporter, LR and vehicle on each delivery, before the e-way bill; the customer's receipt on each delivery (when, by whom, their GRN number), and the deliveries still unacknowledged; the pick list for a draft delivery and for the day's, bin by bin in walking order, on screen and on paper |
| Purchasing | Purchasing Clerk | purchase order → confirm; close a short line; a requisition approved and ordered; the agreed vendor prices and reorder rules |
| Stores | Warehouse Staff, Stores Manager | goods in with batch numbers; stock on hand and its movements; a count of one rack, posted by the manager; a transfer between warehouses; a new item and the other units it is bought or sold in |
| Accounts | AP Manager, Bookkeeper | bill from an order → payment; a journal; trial balance; the month's bank statement matched, its charges posted and closed by the Controller; TDS deducted on a contractor's bill and the month paid over by challan |
| GST | GST Officer | the month's GSTR-1 and 3B, compared with the old system's; each new customer's GSTIN, checked on the portal and entered on its page before its first invoice; an e-invoice and an e-way bill prepared for an invoice; a transporter's freight bill under reverse charge, and its 3.1(d) and 4(A)(3) in the month's 3B; the month's GSTR-2B kept from the portal's file and read against the bills (Input credit against GSTR-2B): which credit is matched, which bills still wait on their suppliers, which filed invoices have no bill here |

The month's GSTR-1 and 3B here hold the week's documents, not the
month's: compare them with the old system's figures for the same
documents. The opening invoices are in neither (docs/IMPORT.md, "What
this does not do").

### Every evening

- One person compares three numbers between the old system and this
  one, and writes them in a shared sheet: receivables owed, payables
  owing, and stock value. A difference that is not explained by
  something the old system does differently is a defect: write down
  the document that caused it.
- Anything that took longer than it should, was refused for a reason
  nobody understood, or could not be done at all goes in the same sheet
  with who, what screen, and what they were trying to do. A screenshot
  is better than a description.

**Passes when**, for the last three working days of the week:

- the three numbers agree with the old system, or every difference is
  explained;
- each of the six desks has done every flow in its row at least once
  without help;
- the GSTR-1 and 3B compiled here agree with what the old system would
  have filed for the same documents;
- a backup was restored into a scratch database and read (RUNBOOK.md,
  "Proving a backup restores").

**Who decides:** the Controller, from the shared sheet, on the last
evening.

**If it does not pass:** Stage 1 is run for another week, the same
desks and the same flows, after what the sheet lists has been fixed or
explained. Stage 2 does not start. Nothing is switched off.

## Stage 2: the plant, the second week

Only after Stage 1 has passed. The six desks of Stage 1 carry on with
their flows, so the three numbers still have everything that moves
them; four desks and three more Stores flows join.

Once, before the first run is costed, the Process Engineer (How it's
made) checks: the recipes, routings, machines and work-centre rates checked against the old system's before the first run is costed; any change to one before it is used; each sack's tape, fabric and bag specification and its print design; each sack's packing recipe (the cover, straps and label a bale takes), on the item; a recipe changed by a change order: a new version to edit, applied from its first day.

| Desk | Role to give them | Their flows this week |
|---|---|---|
| Gate | Security Guard | every vehicle in and out as a gate visit; gross and tare on the weighbridge, typed only when the scale cannot send it; a gate pass for goods leaving that are not a sale (a job-work challan's fabric, a repair going out) and its return; a receipt short on the weighbridge, for the Purchase Manager's claim |
| Floor | Station | a shift's entries at one loom and one extruder; the meter's three dials (kWh, maximum demand in kVA, power factor) copied at the end of the shift from the station, against the meter on that station's line |
| Production | Production Planner, Supervisor | plan → firm → release; the machine schedule; material issued to a run and the day's output and time reviewed against the stations'; the month's forecast and any build-ahead weeks in the master schedule; what the plan says to expedite, defer or cancel; the draw ratio and quench and oven temperatures each tape run actually ran at, and each change as it is made; the shift register marked each day (present, half a day, absent, how late, overtime agreed), by hand or read in from the reader's punch file; yesterday's production by section first thing: made, scrap, waste %, kWh and kWh a kilogramme, and which meter went unread; two or three years of the old system's monthly shipments brought in (import_csv shipment_history), so the seasonal forecast proposes from the first month; the run board (not released, waiting, running, output complete, closed this week) and the machine Gantt |
| Quality | Quality Inspector, Quality Manager | each batch's inspection read and posted; batch status before dispatch; a complaint and its actions; calibration due; goods held at receipt passed to a shelf or failed back to the vendor; an upheld complaint settled by credit, so it shows what it cost; a complaint's batches traced to what made them and to the tape line settings on those runs; what the floor finds wrong written down as a quality alert, acted on, and closed with its root cause or cancelled as not a defect |
| Stores | Warehouse Staff, Stores Manager | fabric out to the laminator on a job-work challan, and what it lost; a customer's own granules received and the unused sent back; covers and straps drawn off the shelf as each bale is pressed, under the packing reason |

The three numbers are compared every evening as in Stage 1, and the
sheet is kept the same way. Stock value now moves with production: a
difference there is traced to the run or the receipt that caused it.

**Passes when**, for the last three working days of the week:

- the three numbers agree with the old system, or every difference is
  explained;
- each desk in the table has done every flow in its row at least once
  without help;
- every weight at the gate in those days came from the scale, typed
  only when the scale could not send it, and every shift's entries
  were made at the station.

**Who decides:** the Production Planner and the Quality Manager for
their desks, and the Controller for the three numbers. All three must
say yes.

**If it does not pass:** Stage 2 is run for another week. Stage 1's
desks carry on meanwhile. Nothing is switched off.

## Stage 3: payroll for one real month, and the rest

Only after Stage 2 has passed. Two different things.

**Payroll, beside the old system, for one whole month.** The old
system pays the people; this one works the same month out from the
same attendance, and the two are compared person by person. The income
tax each slip deducts is compared too: it needs the year's salary tax
schedules confirmed (People > Salary tax) and, at a mid-year go-live,
each person's tax year brought in, or the first month's tax counts none
of the year before it (docs/STATUTORY_REVIEW.md, section 16).

| Desk | Role to give them | The month's flows |
|---|---|---|
| HR | Payroll Officer, Controller | a pay run worked out, posted, and its statutory dues, with the month's PF ECR and ESI files taken off the posted run (the first ESI file uploaded to the portal before any other: its days are the days paid, 30 or 31 for a whole salaried month, and the portal is the judge); the statutory bonus and gratuity accrued in the month's pay run, and gratuity owed set against the provision; the punch file checked before it is kept, the unmarked days of day-rated workers before the run, and absences and overtime read onto the slip |

**Everything else, each flow done once.** Not daily, and not in both
systems: each desk does each of its flows once, on real work, without
help, and ticks it in the shared sheet.

| Desk | Role to give them | Their flows, each once |
|---|---|---|
| HR | Payroll Officer, Controller | somebody taken on, with their department and pay; each labour contractor's licence and the workers it brought; an expense claim from the person to their manager to the books, paid as one journal; an appraisal written, submitted and acknowledged; an opening and its applicants, the one offered hired onto the rolls |
| Maintenance | Maintenance | a service raised from Maintenance due and completed; a breakdown raised from its stoppage; the day's meter readings; Electricity shows each meter's highest demand and latest power factor in the window, the figures the board bills and penalises on; each machine's positions (the bearing seat, the screen pack) with the spare each takes; a spare issued to a job names the position it went to, so how long a bearing lasts on loom 14 is read off the gaps; the critical spares with none on any shelf; a job that fell due is on the home page and in the morning mail, not only on the Due list; the maintenance calendar, month by month, one work centre or all |
| Costing | Controller | the polymer rate sheet and conversion rates against the old costing sheet; the quotation policy; a standard-cost version rolled up, read and published; a sack costed and put on a quotation |
| Sales | Sales Rep, AR Manager | a polymer clause billed at the month's index; a call-off against a schedule; the reminders as they fall due; a buyer's short payment for torn bags credited as a claim, and the quarter's claims by reason; before the order: an enquiry written down as a lead, the call logged with its follow-up, the lead converted to a customer and its first opportunity, valued and quoted from there, won with the order or lost with why; the pipeline by stage at its chance; what each campaign brought; follow-ups due on the home page; a confirmed order's acknowledgement and a proforma invoice (with where to pay, once Settings → Company names the bank) printed and emailed from the order; the reps in teams under a leader, each team's and rep's monthly target, and Targets against sales read beside the Sales report by rep; the pipeline as a board, a lead's warmth read from its facts, and a mail to a lead from its page |
| Purchasing | Purchasing Clerk | an RFQ put to two vendors and awarded; a release against a blanket order; what to reorder, from the rules against stock, orders and commitments; what approved requisitions still need put out for quotes as one request, from To quote or from the requisition, and the award ordering the requisition; the vendor scorecard for the year |
| Stores | Warehouse Staff, Stores Manager | each item's stock class (raw material, packing, stores and spares, semi-finished, finished) for the bank statement |
| Accounts | AP Manager, Bookkeeper | a fixed asset bought and the asset register; a debt written off with its reason; what a cement buyer deducted, recorded from its remittance; the quarter's TDS list against the old system's 26Q; the MSME payments list each week, paying what is near its 45 days first; a transporter's freight bill matched to the deliveries it charges for, and what is not yet billed; the bank's monthly stock statement (stock by class at cost, work in progress, creditors, debtors within ninety days) and the drawing power at the bank's margins, read at any date; the cost centres, a centre named on a bill's expense lines and on a department, and the month's costs by centre footing to the profit and loss; the month closed from the periods screen and a late entry refused; the quarter's budget read against the books; the rent accrual taken from its schedule each month; the bank's own export imported onto the statement; a vendor's remittance advice (the bills it settles, the account it went to) and a customer's payment receipt, printed and emailed from the payment |
| Settings | Controller | each micro and small vendor's Udyam number; the plant's licences (factory, consent to operate, fire NOC, stamping) with when to start renewing each, and each renewal recorded as it comes; Ctrl+K and a number, code, name or lorry registration lands on the record itself, among the kinds the login may read; every list and report leaves as a CSV of its columns; every login's home page opens on what fell due for them (the morning checks), and the cron line in RUNBOOK.md mails the same at six; the old system's records brought in from Bring old records in, a kind at a time, checked and then kept; Health shows the books agreeing with themselves (trial balance, every entry, each control account against its documents, stock against the ledger, closed months, invoice numbers) and the server's backup and disk, and Problems people hit holds every failure under the reference the person was shown, dealt with and noted; a column the office asks for (a customer's credit rating, an item's shelf, a bill's gate pass number) added from Custom fields, with no developer, and filled on the record's own page |

**Passes when:**

- the pay run here agrees with the old system's for the month, person
  by person: net pay, and the PF, ESI and professional tax dues;
  every difference is explained;
- each flow in the second table is ticked, or is written down by the
  Controller as left until after go-live, with the name of who will do
  it and by when.

**Who decides:** the Controller, with the Payroll Officer for the pay
run.

**If it does not pass:** the payroll comparison is run again for the
next month, and the old system goes on paying people until a month
agrees. A flow not yet ticked is done again. Nothing is switched off.

## After the stages

When every stage has passed, choose the go-live date: a month's first
day, so the old system closes a whole month. On that morning, import
the opening position as it stood at the old system's close, run
`go_live_check`, and switch.

## What the pilot cannot tell you

Speed with years of data (the pilot has a fortnight's), and what
happens at a year-end close. Both were measured on generated data and
are in docs/RISKS.md.
