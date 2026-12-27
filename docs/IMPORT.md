# Bringing the old system's records in

Once, at go-live, from CSV files saved out of the old system or a
spreadsheet (UTF-8; a spreadsheet's byte-order mark is fine). Brought in
in this order, because each needs the ones before:

| Order | Kind | What it makes |
|---|---|---|
| 0 | `accounts` | The plant's own accounts beside the seeded chart: each bank, loan, asset class and expense head on the old trial balance |
| 1 | `parties` | Customers, vendors, with GST details, credit limit, billing address |
| 2 | `employees` | Employees with department and manager, and their logins |
| 3 | `customer_reps` | Which rep each customer belongs to |
| 4 | `items` | Items with their unit, HSN and costing |
| 5 | `tape_specs`, `fabric_specs`, `bag_specs` | What the plant makes, each building its bill of materials and inspection plan (`film_specs`, `liner_specs` likewise) |
| 6 | `opening_stock` | One posted stock adjustment a warehouse |
| 7 | `open_invoices` | Posted invoices still owed, one per old invoice |
| 8 | `open_bills` | Posted bills still owing, one per old bill |
| 9 | `opening_balances` | One posted journal entry for every other balance |
| 10 | `open_sales_orders`, `open_purchase_orders`, `open_receipts` | The order book: what is still to deliver and to receive, confirmed; `open_receipts` also brings goods received and not yet billed |
| 11 | `fixed_assets` | The asset register, with what the old system had depreciated |
| 12 | `compensation` | Each employee's pay components |
| 12a | `salary_tax_years` | Each employee's tax year: the regime chosen, a previous employer's salary and tax, and at a mid-year go-live the old payroll's year to date |
| 12b | `tds_year_to_date` | At a mid-year go-live, what the old books credited each vendor under each TDS section in the year so far, and how much of it was never taxed |
| 13 | `price_lists`, `vendor_prices` | Customer price lists and what vendors charge |
| 14 | `shipment_history` | Months shipped from the old system, for the forecast |

**From the office:** Settings, *Bring old records in*. Choose the kind,
download its blank file, fill it, choose it back in (or paste its rows),
*Check*, then *Keep*. The controller holds the right (`core.import_records`);
what is kept is stamped with who brought it in. The command below does the
same from the server.

```bash
python manage.py import_csv parties parties.csv --template   # a blank file to fill in
python manage.py import_csv parties parties.csv              # dry run
python manage.py import_csv parties parties.csv --commit     # keep it
python manage.py go_live_check                               # then: is it ready?
```

`--template` writes a file holding only the header row, the columns in
order; it never writes over a file that exists. With Docker, run each
as `docker compose run --rm web python manage.py ...` with the files in
`imports/`, which the container sees as `/app/imports/`.

**A dry run is the default.** It checks every row through the same
rules as a record typed in, lists every problem as `row N, column:
message` (row 1 is the header), and keeps nothing. A file goes in whole
or not at all: one bad row and nothing from the file is kept, even with
`--commit`. Fix the file and run it again.

Lists of choices are the system's own words (`customer`, `fifo`,
`regular`). Dates are `YYYY-MM-DD` or `DD-MM-YYYY`. Yes-or-no columns
take `yes`/`no`. Columns not listed are ignored; a column left empty
takes the default.

## The opening position is documents, not bare balances

Receivables, payables and stock come in as invoices, bills and a stock
adjustment, so they age, can be paid and allocated, and reconcile to the
ledger like anything else. Each posts against one **opening-balance
account** (an equity account, say `3900 Opening balances`), and so does
the journal entry for everything else. Once the opening position is in, that account
holds the old system's equity; if it does not, something was left out.

Before the opening position, the plant needs:

- the opening-balance account;
- an adjustment reason with code `OPENING` (or name another with
  `--reason`) whose account is the opening-balance account;
- the company's default receivable and payable accounts.

`setup_indian_books` and then `setup_stores` (RUNBOOK.md, "First
installation") make all three: `3900 Opening balances`, the `OPENING`
reason posting to it, and the company's defaults. A plant whose chart
already has its own opening-balance account names its reason with
`--reason`.

## Columns

`*` is required.

### accounts

`code*`, `name*`, `account_type*` (`asset`, `liability`, `equity`,
`income`, `expense`), `parent` (code of an account of the same type,
above in this file or already in), `currency` (code; default the base),
`holds_money` (`yes` for a bank, cash box, card or overdraft: what
payments are made from or into).

`setup_indian_books` has already made the standard chart (RUNBOOK.md);
this adds the rest of the old trial balance, so `opening_balances` has an
account for every line. A code already in the system is refused, not
updated: pick codes the seeded chart does not use (`python manage.py
shell -c "from apps.accounting.models import Account; [print(a) for a in
Account.objects.all()]"` lists them, as does Accounts, Chart of accounts).

### parties

`code*`, `name*`, `roles*` (`customer`, `vendor`, `employee`, `other`;
several separated by `;`), `legal_name`, `email`, `phone`, `currency`
(code), `payment_terms` (code), `gstin`, `gst_state` (two-digit state
code), `gst_registration` (`regular`, `composition`, `sez`,
`unregistered`, `overseas`), `credit_limit` (customers only),
`address_line1`, `address_line2`, `city` (required with an address),
`state`, `postal_code`, `country` (two-letter code).

What is deducted and when a vendor is paid by: `pan` (read off the
GSTIN when there is one; a PAN that differs from the GSTIN's is
refused), `tds_section` (the code on the TDS sections screen, `194Q`,
`194C`; vendors only), `msme_category` (`micro`, `small`, `medium`) and
`udyam_number` (`UDYAM-WB-01-0012345`, needed with a category). A micro
or small vendor is paid within 45 days or the expense waits for the
payment before it is deducted (section 43B(h)), so the category is worth
the column. One PAN is one person: a PAN already on another party is
refused unless both parties carry a GSTIN (one person registered in two
states).

Where the money goes: `bank_account_name` (as the bank holds it),
`bank_name`, `bank_account_number`, `bank_ifsc`. **The account comes in
unconfirmed.** No payment goes to it until someone other than whoever ran
the import confirms it on the party's page, against the vendor's
cancelled cheque or letter: that is the check that stops a changed
account number in a file paying the wrong person. `go_live_check` lists
accounts still unconfirmed.

A code already in the system is refused, not updated.

### employees

`employee_number*`, `name*`, `hire_date*`, `party_code` (default the
employee number; a party that exists is given the employee role),
`department` (code, made beforehand in the admin), `manager` (the
manager's employee number, in this file or already in), `job_title`,
`email`, `username` (the login: made if new, linked if it exists and
is no one else's), `sales_rep`
(`yes` makes them a sales rep, who can then carry customers), `uan`
(provident fund, twelve digits) and `esi_number` (the ESI IP number,
ten digits): the monthly PF and ESI files name each person by these. `work_state` (`MH`, `WB`: whose professional tax
and welfare fund schedules apply; needed once two states' schedules are
loaded) and `gender` (`female`, `male`, `other`: Maharashtra's
professional tax exempts a woman's salary up to 25,000, a man's up to
7,500, and someone whose gender is not said is taxed as a man;
`go_live_check` names them).

Their pay details, on the same row: `account_holder`, `account_number`
(nine to eighteen digits) and `ifsc`, all three or none; `pan`,
`date_of_birth`; and for the minimum-wage check `scheduled_employment`,
`wage_zone` and `skill` (`unskilled`, `semi_skilled`, `skilled`,
`highly_skilled`). The account number, PAN and date of birth are sealed
in the database as one typed in is. Only a person the file makes gets
them: an existing employee's bank account is changed on their page.
Before the first pay run, compare each account against the old system's
last salary bank file; Stage 3 of PILOT.md does that in full.

No roles column: a login's roles are given on the Logins screen, by
someone who holds them, and a file with a `roles` cell filled is refused
on that row.

With `--commit`, `--passwords-out <file>` is required: each new login's
first password is written there, readable only by whoever ran the
import, and never shown on the screen. The file is made before anything
is kept, and a name that exists or a folder that cannot be written to
refuses the import. Under Docker the application's own user cannot
write to `imports/`, so this one command runs as root, and the file is
then root's to read (`sudo cat imports/first_passwords.csv`):

```bash
docker compose run --rm --user root web python manage.py import_csv employees /app/imports/employees.csv --commit --passwords-out /app/imports/first_passwords.csv
```

 Hand each out, have it changed at
the first sign-in, and delete the file. Someone with no manager and no
department manager has their leave decided by HR, who may decide anyone's.

### customer_reps

`customer*` (code), `rep*` (the rep's employee number, made a rep with
`sales_rep` yes in the employees file). A rep sees their own customers
and nobody else's, so a customer left out here is seen by no rep until
the AR Manager sets one on the customer's sales terms; `go_live_check`
counts them. Run again to move a customer to another rep.

### items

`sku*`, `name*`, `uom*` (unit code), `hsn_code`, `item_type` (`goods`,
`service`), `track_inventory` (default yes), `costing_method`,
`tracking`, `sale_price`, `standard_cost`.

`stock_class` (raw_material, packing, consumable, semi_finished or finished) groups the item on the bank's stock statement; left blank it shows there as unclassified until the controller sets it.

`sales_taxes` and `purchase_taxes` (codes separated by `;`: a tax, such
as `CGST9;SGST9`, or a tax group, such as `GST18`, meaning every tax in
it) are what a line of the item takes when it names none. Give each
taxed good its intra-state pair: the party's fiscal position turns it
into IGST across a state line. **An item left without them is read as
bearing no tax**, and its orders, invoices and bills go out with no GST;
`go_live_check` lists goods that declare none.

### opening_stock — dated the day the books opened

`sku*`, `warehouse*` (code), `quantity*` (above nothing), `unit_cost*`
(what one stocking unit is worth), `lot` (batch code; made if new),
`bin` (the storage bin's code in that warehouse; a pickable bin, not an
aisle), `expires_on` and `manufactured_on` (the lot's dates; a date with
no lot is refused). First expired, first out picks by the expiry, and a
lot brought in without one is picked last whatever its age. One lot has
one expiry: a row giving another date for a lot already on file, in this
file or before it, is refused.

The stock is what was counted on the day the books opened (Settings,
Books opening), and the adjustment is dated that day, so the trial
balance at the opening day holds it beside the balances and the
register. Until the day is set the file is refused: `Set the day the
books opened (Settings, Books opening) first: opening stock is what was
counted on it.` A `--date` given must be that day; any other is refused:
`2026-04-10 is not the day the books opened (2026-04-01); the books
setting says when, and the import follows it.` A count taken on a later
day is worked back to the opening day before the file is filled; what
moved since is entered as it happened.

### open_invoices and open_bills — against the opening-balance account

`customer*` or `vendor*` (code, of a party with that role),
`reference*` (the old document's number: refused if that party already
has one with it), `date*` (the old document's date), `amount*` (what is
still owed, tax included), `payment_terms` (code; default the party's),
`currency` (code; default the party's), `exchange_rate` (the rate the old
books held it at: it posts at the rate table's rate for its date, and a row
whose rate differs is refused rather than brought in at another base). A
row in a foreign currency needs its day's rate in the rate table (Settings,
Exchange rates) before it comes in; without one it is refused beside
`exchange_rate`, and the file's rate is never used in its place. The
reference must be the old
invoice's number exactly as it was filed: a credit note with GST raised
on it later is reported against that number.

Both wait for the books' opening day (Settings, Books opening): until
it is set every row is refused, as the stock and the balances are. Each
document stands against the opening-balance account set there, so that
account is nothing again once the stock, the documents and the opening
balances are all in. An `--against` given must be that account; any
other is refused: `3000 is not the opening-balance account (3900) the
books opened against (Settings, Books opening): leave --against out, or
give that one.` Opening stock is held to it too: a `--reason` that
posts to another account is refused.

The due date follows from the date and the terms, as it would for a new
invoice, so aging is right from the first day. Only what is still owed
comes in: an old invoice paid in part comes in at its unpaid part. A
credit owed back to a customer is not an open invoice; record it as a
credit note after go-live.

### opening_balances — dated the day the books opened

`account*` (code), `debit` or `credit` (one, above nothing),
`description`. Every other balance on the old trial balance: bank,
loans, deposits, GST ledgers, and the opening-balance account itself,
so the file balances. The receivable, payable, inventory and
goods-received accounts are refused here: they come in as documents.
So are the cost and accumulated-depreciation accounts of every asset
category: the asset register (`fixed_assets`) posts them, each asset
its own.

Neither the command nor the screen asks for `--date` or `--against` for
any opening kind: Settings, Books opening holds the day and the account,
and a file run before it is set is refused in words that say so. One
given all the same must agree with the setting.

### tape_specs, fabric_specs, bag_specs, film_specs, liner_specs

The columns are the specification's own fields, in the template's order;
`code*` and the items and specifications it names are required, the rest
take the model's defaults. An item is named by its `sku`, a tape or
fabric specification by its `code`, a routing by its `code`. Choices are
the system's words (`tubular`, `valve`); yes-or-no columns take yes or no.
Each specification builds its bill of materials and inspection plan as it
is kept, so tapes come before the fabrics woven from them and fabrics
before the bags cut from them. A weighed item must be stocked in the base
weight unit (kg); a bag item in a count.

### open_sales_orders and open_purchase_orders

One row per line; rows with the same `customer*` (or `vendor*`) and
`reference*` (the old order's number) make one order, dated `date*`, in
`currency` (default the party's) and, for sales, on `payment_terms`
(default the customer's). The old order's number is kept as the order's
own *old system's number*: shown on the order, found by the order list's
search, and written back by the exit export. It is not the customer's PO.
That comes from `customer_po` and `customer_po_date`, which every invoice
raised against the order prints as the buyer's order; a purchase order's
vendor reference comes from `vendor_reference`. Both are read off the
order's first row. Each line: `sku*`, `description`, `quantity*`
(what is still to deliver or receive, above nothing), `uom` (default the
item's), `unit_price*`, `delivery_date` / `expected_date`, `warehouse`
(code), `taxes` (codes separated by `;`, a tax or a tax group; blank takes the item's, `none` says none). An order is confirmed once all
its rows are in, under the same rules as one typed in — an approval the
policy would ask for is reported as a problem, not skipped. An order in a
foreign currency is weighed at its date's rate when it is confirmed, so that
rate is entered first (Settings, Exchange rates), or the row is refused
beside `currency`. Deliveries already made in the old system are not
brought in: the quantity is what is left.

### open_receipts — goods received and not yet billed

A purchase order the old system had received goods on and not yet been
billed for. The columns of `open_purchase_orders`, and four more:
`received` (what of the row's `quantity` came in and is not billed;
blank or 0 for a line with nothing received), `received_on` (the day it
came in: on or before the books' opening day, or it is refused beside
that column), `receipt` (the old receipt's number; rows of one order,
day and receipt make one receipt) and `exchange_rate` (the rate the old
books held a foreign-currency receipt at: it posts at the rate table's
rate for its day, which must be entered first, and a row whose rate differs
is refused). The row's
`quantity` is the line's whole open quantity: what is still to come and
what came in unbilled. A line with goods received names its `warehouse`.

The receipt is an opening one: it moves no stock (the goods are on the
shelf already, from `opening_stock`) and puts their value on goods
received not invoiced against the opening-balance account, so the
vendor's bill, matched to it as to any receipt, clears that account to
nothing. A debit note on that bill, and a return of the opening receipt,
work as for any other. The same file kept twice is refused: an order
reference a vendor already has is not brought in again. Bring it in
after `opening_stock`, where the old system's goods-received balance
would otherwise go: `opening_balances` refuses that account.

### fixed_assets — dated the day the books opened

`name*`, `category*` (code), `vendor` (code), `acquisition_date*`,
`in_service_date` (default the acquisition date; on or before the
go-live date), `cost*`, `salvage_value` (default the category's
residual: 5% of cost under Schedule II, otherwise 0; a 0 typed stays
0), `life_months`
(default the category's), `depreciated_to_date` (what the old system
had charged by the go-live date), then what the asset stands on:
`method` (`straight_line` or `none`), `asset_account` and
`accumulated_account` (account codes, each an asset account that holds
no money) and `tax_block` (code). An asset keeps these from the day it
went into service, whatever its category says later; each blank, or
the column left out, takes the category's as it stands at the import.
Fill them when the category has moved since the asset went into
service, or the asset comes in on the category's new method and
accounts. The way out (`export_for_exit`) writes all four for every
asset. The asset goes into service with that figure recorded against
it and posts its own opening entry on the day the books opened: its
cost to its asset account, what was depreciated to its accumulated
account, the rest against the opening-balance account. Leave those
accounts out of `opening_balances`: it refuses a category's, and an
asset whose accounts the balances already carry is refused. This
system charges only the months after the go-live date. Cut over at a
month end, so no month is split between the two systems.

### compensation

`employee_number*`, `component*` (pay component code), `amount*`,
`effective_from*`, `effective_to`, `note`.

### salary_tax_years

What a person's income tax on salary rests on beyond this payroll, a tax
year's (People > Tax years): `employee_number*`, `year_start*` (the tax
year's first day, 1 April), `regime` (`new`, the default, or `old`),
`previous_salary` and `previous_tax` (a previous employer's in the year,
from the person's Form 12B), `brought_salary` and `brought_tax` (at a
mid-year go-live, what the old payroll paid and deducted in the year
before the books opened), `deductions` (old regime only: the year's
deductions and exemptions the accountant verified), `note`. Without a row
a person is on the new regime with nothing else. Bring it in before the
first pay run of the year, or the first month's tax leaves the old
payroll's year out; a tax year is refused twice for one person.

### tds_year_to_date

At a mid-year go-live, a vendor's financial year so far under a TDS
section, from the old books: `vendor*` (code), `section*` (194C, 194Q,
...), `year_start*` (1 April), `credited*` (what was credited to them
under the section in the year before the books opened, each bill at its
taxable value, paid or not), `untaxed` (of it, what no tax was deducted
on), `note`. The new books count `credited` towards the year's threshold,
and the first deduction that passes it takes `untaxed` in, once. Without
it a vendor's year starts at go-live: under 194C an old 90,000 and a new
20,000 would pass the 1,00,000 unnoticed, and 194Q's 50 lakh would count
from nothing. Not needed at a 1 April go-live.

### price_lists and vendor_prices

`price_lists`: `price_list*` (code; made on first sight with
`price_list_name` and `currency`), `sku*`, `min_quantity` (the volume
break, default 1), `unit_price*`. `vendor_prices`: `vendor*` (code),
`sku*`, `unit_price*`, `currency` (default the vendor's), `min_quantity`,
`vendor_item_code`, `lead_time_days`, `valid_from`, `valid_to`,
`is_preferred`.

### shipment_history

`sku*`, `warehouse*` (code), `month*` (`2025-04` or `2025-04-01`),
`quantity*` (shipped less returned that month, in the item's stock unit,
nothing or more), `note` (where the figure came from). Two or three
years of it, so the seasonal forecast has a past to read from the first
month; without it the forecast proposes nothing until a year of
deliveries has gone through here. Only months this system did not ship
in itself: a month with posted deliveries is refused, because it is
counted already. Run again to correct a month; the figure is replaced.
The planner also sees and keeps it under Planning, Shipment history.

## What this does not do

- It does not update a record that exists; it only adds.
- It does not bring in history: old paid invoices, past stock movements
  or past orders. Look them up in the old system.
- Deliveries and receipts already made against an open order are not
  brought in; the order comes in at what is left of it.
- An opening invoice or bill is dated in a period the old system
  already filed GST for. Do not compile GSTR-1 or GSTR-3B for periods
  before go-live in this system: they would list the opening invoices
  as supplies with no tax.
