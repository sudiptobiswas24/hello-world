# Statutory outputs: a pack for the accountant to check

Prepared 11 November 2026 from the demo plant (Deccan Polysacks Pvt Ltd, GSTIN 27AAECD4821K1ZL, Maharashtra),
for the month of **September 2026**. Every file was produced the way the office would produce it: signed in as
the demo accountant, payroll officer or purchase officer, through the application's own screens' endpoints.
Nothing was filed anywhere; the system files nothing by itself.

Until now each of these outputs had been checked only by the person who wrote the code. This pack is for someone
outside to check in about an hour. Each section below is one output: what the file is, the three or four figures
to compare with the old system or the portal, what an independent recomputation found, and the questions only
you can answer.

**How the figures were checked.** A separate script (not the application's code) rebuilt every headline total
from the document lines in the database: quantity x price x exchange rate, rounded per line; tax as taxable
value x the rate, rounded per line; payroll from the payslip lines. 77 figures were compared. 74 agree to the
paisa. The other three are not sums that failed: two show what provident fund wages would be under a different
*rule* (section 7), and one is the 2B match, where nothing was uploaded to match against (section 4).

**What is real and what is not.** The demo plant is invented. On top of it, five things had to be entered before
some files would come out at all, because the demo plant lacks them: a UAN and a date of birth for each of the
14 employees (invented numbers), a company address, the date e-invoicing began (1 April 2026), the dated
statutory figures from the `statutory/` folder, and a confirmation of the 194C rate. Three outputs could not be
produced with any content even so: the e-way bill, the export e-invoice and a TDS deduction with its challan.
Those sections say why.

Marks used below for the form of each file: **matches** (agrees with the format as the reviewer knows it),
**differs** (and how), **cannot verify** (needs the government's current specification, which the reviewer did
not have; rules change, so treat every "matches" as "matched what was known in mid-2026").

---

## 1. GSTR-1 (outward supplies), September 2026

Files: `gstr1_2026-09_summary.json` (the tables as the office reads them) and
`gstr1_2026-09_offline_tool.json` (the same figures in the shape meant for GSTN's offline tool).

| Compare | Figure in the file |
|---|---:|
| B2B invoices (table 4A), count | 4 |
| B2B taxable value | 33,88,200.00 |
| B2B tax: IGST / CGST / SGST | 3,18,816.00 / 1,45,530.00 / 1,45,530.00 |
| B2B invoice value | 39,98,076.00 |
| Exports without payment of tax (table 6A): 1 invoice, USD 17,100 at 83.45 | 14,26,995.00, IGST nil |
| HSN 63053300: quantity to registered buyers / exported | 2,97,000 nos / 90,000 nos |
| Documents issued (table 13) | INV-2026-00005 to INV-2026-00009: 5 issued, 0 cancelled |

By place of supply, all at 18%: Maharashtra (27) 16,17,000; Karnataka (29) 6,27,600; Madhya Pradesh (23)
2,73,600; Andhra Pradesh (37) 8,70,000. Recomputed independently: no difference on any figure.

Form:
- Section names `b2b`, `b2cl`, `b2cs`, `cdnr`, `cdnur`, `exp`, `at`, `txpd`, `nil`, `hsn`, `doc_issue`, and the
  keys inside a B2B invoice (`ctin`, `inum`, `idt` as dd-mm-yyyy, `val`, `pos`, `rchrg`, `inv_typ`, `itms` /
  `itm_det` with `rt`, `txval`, `iamt`, `camt`, `samt`, `csamt`); `fp` as `092026`: **matches**.
- The export under LUT is shown as `exp_typ: WOPAY`, zero-rated, IGST 0, as the owner decided: **matches**.
- HSN summary: the file writes `"hsn": {"b2b": [...], "b2c": [...]}`. The reviewer's recollection of the
  offline tool after the 2025 split of table 12 is `hsn_b2b` and `hsn_b2c`: **differs, to be confirmed in the
  tool**.
- Export invoice lines are written nested (`num`, `itm_det`). The reviewer's recollection is that export lines
  are flat (`txval`, `rt`, `iamt`, `csamt`): **differs, to be confirmed in the tool**.
- The export invoice carries no shipping bill number, date or port code (`sbnum`, `sbdt`, `sbpcode`); the system
  does not hold them: **differs** (they are optional to upload, but needed before a refund).
- The file has no `gt` / `cur_gt` (turnover), `version` or `hash` header: **cannot verify** whether the tool
  still wants them.
- HSN digits: every line carries 8 digits (63053300), enough at any turnover: **matches**. The return itself
  does not warn about a 4-digit code; only the e-invoice refuses fewer than 6.

Questions for you:
1. Please load `gstr1_2026-09_offline_tool.json` into the current offline tool. Does it import cleanly? If
   not, which sections does it refuse?
2. An export under LUT is reported here at rate 0% with IGST nil, in table 6A and in the HSN summary (B2C
   table). Do you report such a supply at 0%, or at the goods' own rate (18%) with the tax left nil?
3. The demo bills woven polypropylene sacks under HSN 6305 33 00 at 18%. The reviewer recalls a CBIC circular
   placing PP woven sacks under 3923 at 18%, and chapter 63 at other rates. Which heading and rate does the
   plant actually bill under?
4. Does the export's place in the HSN summary (the B2C table) agree with how you file it?

## 2. GSTR-3B (monthly summary), September 2026

File: `gstr3b_2026-09.json`.

| Compare | Figure in the file |
|---|---:|
| 3.1(a) taxable outward supplies | 33,88,200.00 |
| 3.1(a) IGST / CGST / SGST | 3,18,816.00 / 1,45,530.00 / 1,45,530.00 |
| 3.1(b) zero-rated (the export) | 14,26,995.00, IGST nil |
| 4(A)(5) input tax credit: IGST / CGST / SGST | 3,26,880.00 / 35,685.00 / 35,685.00 (3,98,250.00 in all) |

Recomputed independently from the purchase bills and sales invoices: no difference. The same figures stand in
the GST ledger accounts for the month (output 2201-2203, input 1311-1313).

The file itself lists what it does not build: imports (4(A)(1), (2)), credit reversed or ineligible (4(B),
4(D)), amendments, e-commerce operators, and the set-off in table 6.1 other than reverse charge. So it gives
the tax and the credit, not the cash to pay.

Questions for you:
1. The credit in 4(A)(5) is every posted bill from a registered regular supplier in the month. It is **not**
   limited to what GSTR-2B shows, and the file gives no warning: for September the 2B match (section 4 below)
   says none of the three bills (taxable 22,12,500, tax 3,98,250) is in a 2B statement, and 3B still shows the
   whole 3,98,250. Should 3B claim only what is in 2B, or warn, or stay as the books with the match read beside
   it?
2. Is it acceptable that the set-off (which credit pays which tax) is done by you on the portal and not here?

## 3. ITC-04 (goods sent to job workers), April to September 2026

File: `itc04_2026-04_to_2026-09.json`. It is empty: the demo plant sent nothing out for job work in the half
year. The file says it does not build table 5B (job worker to job worker), table 5C (supplied from the job
worker's premises) or components sent on a subcontract purchase order. **Cannot verify** the form on an empty
file.

Question: does the plant send material on subcontract purchase orders? If so, this return will understate what
went out, and you will need another list.

## 4. GSTR-2B match, September 2026

File: `gstr2b_match_2026-09.json`. No 2B statement was uploaded for the demo, so every bill is listed as "not
in 2B": six bills, taxable 41,56,000.00. The list runs from the start of the financial year to the month asked,
so August's three bills (19,43,500.00) appear beside September's three (22,12,500.00).

Question: when you ask for September, do you expect earlier months' unmatched bills in the same list?

## 5. E-invoice (one invoice)

Files: `einvoice_INV-2026-00005.json` (within Maharashtra, CGST + SGST) and `einvoice_INV-2026-00006.json` (to
Karnataka, IGST). The `payload` inside each is what would be sent to the invoice registration portal.

| Compare (INV-2026-00006) | Figure in the file |
|---|---:|
| Assessable value | 6,27,600.00 |
| IGST | 1,12,968.00 |
| Invoice value | 7,40,568.00 |
| Lines | 30,000 nos at 14.20 and 18,000 nos at 11.20, HSN 63053300, 18% |

Recomputed: no difference; the lines' values add to the invoice value.

Form, against schema version 1.1 as the reviewer knows it: `Version`, `TranDtls` (`TaxSch`, `SupTyp`),
`DocDtls` (`Typ`, `No`, `Dt` as dd/mm/yyyy), `SellerDtls` and `BuyerDtls` (`Gstin`, `LglNm`, `Addr1`, `Loc`,
`Pin`, `Stcd`, and `Pos` for the buyer), `ItemList` (`SlNo`, `IsServc`, `HsnCd`, `UnitPrice`, `TotAmt`,
`AssAmt`, `GstRt`, `TotItemVal`), `ValDtls` (`AssVal`, `TotInvVal`): all present, **matches**. The file warns
that the invoice is more than 30 days old.

Not produced: the e-invoice for the **export** (INV-2026-00007). The demo customer's address names no country,
the system refuses the payload without one, and an address already printed on a posted invoice cannot be
changed. From reading the code, an export under LUT would go as `SupTyp: EXPWOP` with `GstRt` 0 and IGST 0:
**cannot verify** against the portal.

Questions for you:
1. For an export under LUT, does the portal accept the item at rate 0, or does it want the goods' rate (18%)
   with the tax amount nil?
2. From which date, and above which turnover, does the plant e-invoice? The system only asks the date.

## 6. E-way bill (one invoice)

Not produced. Every demo address has no state, the e-way bill builder refuses a delivery address without one,
and the address of a posted invoice cannot be corrected afterwards. (The e-invoice for the same invoice was
built, because it reads the state from the buyer's GSTIN.) **Cannot verify** the form.

Open question already on the register, **O449**: when goods are billed to one party and shipped to another's
premises, the e-way bill names the buyer (GSTIN and name) at the third party's address, and gives no GSTIN or
name for the party the goods actually go to. Illustration: billed to a buyer in Pune, delivered to a job worker in
Mysuru; the bill would show the Pune buyer's GSTIN against the Mysuru address. The e-invoice does name the
consignee. What do the portal's "ship to" fields need: the consignee's own GSTIN and name, or the buyer's?

## 7. Provident fund ECR, September 2026

File: `ecr_2026-09.txt`. One line a member: UAN, name, gross wages, EPF wages, EPS wages, EDLI wages, employee
share, EPS share, employer's difference, NCP days, refund of advances, separated by `#~#`.

| Compare | Figure in the file |
|---|---:|
| Members | 14 |
| Gross wages / EPF wages | 5,75,500 / 5,75,500 |
| EPS wages and EDLI wages (15,000 a member) | 2,10,000 |
| Employee share (12%) | 69,060 |
| Pension share (8.33% of EPS wages) | 17,500 |
| Employer's difference | 51,560 |
| Total owed to the fund in the books (PF payable) | 1,38,120 |

The arithmetic agrees line by line: 12% of the EPF wages in the file, 8.33% of the EPS wages (1,249.50 rounds
to 1,250 a member), and the difference. Example, first line: gross 80,000, EPF wages 80,000, EPS wages 15,000,
employee 9,600, pension 1,250, difference 8,350.

Form: eleven fields, `#~#`, whole rupees, one member a line: **matches** the ECR layout as the reviewer knows
it. Not present: any header, or the establishment's totals; the reviewer believes the portal wants neither.

What differs is the **rule the demo plant is set up with**, not the sums:
- The demo takes provident fund on basic **plus house rent allowance**, with no wage ceiling. The first member
  has basic 62,000 and HRA 18,000 and pays 9,600. On basic alone it would be 7,440; on basic limited to 15,000
  it would be 1,800. For the whole plant: EPF wages 5,75,500 in the file, 4,47,500 on basic alone, 2,10,000
  on basic limited to 15,000. The plant's own setup command (as opposed to the demo) takes basic and dearness
  allowance up to the ceiling.
- The books owe 1,38,120. Nothing is calculated for EPF administration charges or the EDLI contribution. By
  the reviewer's arithmetic at 0.5% each: 2,877.50 on EPF wages and 1,050.00 on EDLI wages, so the challan
  would be about 1,42,048, not 1,38,120.
  *Since built (O536, section 15): 2,878 and 1,050, the charge rounded to the rupee on the totals.*

Questions for you:
1. On what wages does the plant pay provident fund: basic and DA only, and limited to the ceiling or on full
   wages? Is HRA ever included?
2. Should the system work out the administration charge and the EDLI contribution, or do you add them when
   paying the challan?
3. The figures on file say the wage ceiling rose from 15,000 to **25,000 on 17 September 2026** (S.O. 5109(E),
   noted as "Gazette not read", waiting for your confirmation), and that the system will pay the whole of
   September at whatever ceiling stands on the 30th. This ECR was worked at 15,000. Is the notification as
   described, and is September paid at 15,000, at 25,000, or split at the 17th? At 25,000 the pension share of
   a member earning more than that would be 2,082.50, not 1,250.
4. No member here is over 58. The system stops the pension share from the month after a member turns 58 and
   puts the whole employer share to EPF. Is that how you file?

## 8. ESI monthly contribution, September 2026

File: `esi_2026-09.csv`: IP number, name, days, wages, reason code, last working day.

| Compare | Figure |
|---|---:|
| Insured persons (wages up to 21,000) | 1 (wages 20,500, 30 days) |
| Employee 0.75% | 154 (153.75 rounded up) |
| Employer 3.25% | 667 (666.25 rounded up) |
| ESI payable in the books | 821 |

Recomputed: no difference. Two people on 22,200 and 23,500 are correctly left out.

Form: the six columns of the portal's upload template as the reviewer remembers them: **cannot verify** the
exact heading text, and the portal takes a spreadsheet, so this is to paste in.

Questions for you:
1. The wages (20,500) include HRA. Is that right for ESI at the plant?
2. Days are given as 30 for a month in which the payslip says 22 days paid. Which does the portal want?
3. A person who crosses 21,000 mid-way through a contribution period stays covered to its end. The system
   holds a six-month coverage rule; please test one such person against your records.

## 9. Professional tax (Maharashtra), September 2026

File: `professional_tax_2026-09.json`.

| Compare | Figure |
|---|---:|
| People taxed | 13 of 14 |
| Tax for the month | 2,600 (200 each) |
| Wages in the register | 5,52,700 |

Recomputed against the Maharashtra schedule as the reviewer knows it (men: nothing to 7,500, 175 to 10,000,
200 above; women: nothing to 25,000, 200 above; 300 in February): no difference. The one person not taxed is
a woman on 22,800. **Matches.** The system keeps no Form III-B; this is a register to fill it from.

Question: does every employee work in Maharashtra? The system reads the schedule from each person's work state.

## 10. Payslip

Files: `payslip_2026-09_first.pdf` (employee 101) and `payslips_2026-09.json` (all 14).

Employee 101: basic 62,000 + HRA 18,000 = 80,000; provident fund 9,600; professional tax 200; net 70,200.
Recomputed: no difference. The slip shows the employer's provident fund share (9,600) beside it.

Questions for you: does the slip need the UAN, the PF and ESI numbers, the bank account, and leave balances
printed on it for your inspector? It carries none of them. See also question 1 of section 7: the 9,600 is on
basic plus HRA.

## 11. TDS: the quarter's list and a challan, July to September 2026

Files: `tds_quarter_2026-07_to_2026-09.json`, `tds_challans.json`, `tds_deductions.json`. All three are
**empty**. The demo plant deducts no tax, and one could not be entered: it has no TDS sections until the
statutory figures are loaded, the loaded rates wait for the accountant's confirmation, and the demo's chart of
accounts has no TDS payable account for a section to owe into. The independent check of TDS by section could
therefore not be done.

What the empty file does show is its heading: TAN PNED04821F, "Income-tax Act 2025", "Form 140", "Challan ITNS
281N". The rates on file from 1 April 2026 cite section 393(1) of the 2025 Act (contractors 1% and 2%,
professional fees 10%, technical fees 2%, rent 2% and 10%, commission 2%, purchase of goods 0.1%), each from
secondary sources and each waiting for confirmation. **Cannot verify** any of these names or rates.

Questions for you:
1. Under the Income-tax Act 2025, what are the quarterly statement and the challan called, and are "Form 140"
   and "ITNS 281N" right?
2. Please confirm or correct each rate and threshold on the TDS rates screen; nothing can be deducted at a
   rate until you do.
3. The quarter's list is a working list (deductee, PAN, section, amount credited, rate, tax, challan, date
   paid). It is not the file the return utility takes. Is a list enough for your return preparer?
4. What is the quarterly statement of tax deducted from non-residents (27Q under the 1961 Act) called under the
   Income-tax Rules 2026? The sources disagree (144 in one, 140 in another). Until you name it, the system names
   27Q only for quarters up to March 2026 and refuses to record such a statement for a later quarter (O967).

## 12. MSME payments list, April to September 2026

File: `msme_bills_2026-04_to_2026-09.json`.

| Compare | Figure |
|---|---:|
| Bills from micro and small vendors | 1 (BILL-2026-00002, Western Masterbatch, small, Udyam on file) |
| Value | 2,34,230.00 |
| Due under the Act / paid | 13 September 2026 / 8 September 2026 |
| Unpaid past its day at 30 September (section 43B(h)) | nil |

Recomputed: count and value agree. The due day is the agreed 30 days from the bill of 14 August, inside the 45.

Open question already on the register, **O500**, in two parts:
1. A bill with no payment terms is read as "nothing agreed", so the Act's 15 days apply. Illustration: goods
   accepted 1 June, no terms on the bill: due 16 June. If there was an unwritten understanding, the limit would
   be 45 days: 16 July. Which should the system assume when the bill is silent?
2. While a written objection to the goods stands on a bill with no terms, the system counts from the bill's
   own date, because the Act names no day. Is that the day you would use?

## 13. Tax invoice (PDF)

Files: `tax_invoice_INV-2026-00005.pdf` (Maharashtra), `tax_invoice_INV-2026-00006.pdf` (Karnataka),
`tax_invoice_INV-2026-00007.pdf` (export).

INV-2026-00005: 1,65,000 nos at 9.80, taxable 16,17,000.00, CGST 9% 1,45,530.00, SGST 9% 1,45,530.00, total
19,08,060.00, in words. It shows both GSTINs, both states with codes, place of supply, HSN, "Reverse charge
No", "Original for recipient" and a signatory line: **matches** rule 46 as the reviewer knows it.

The export invoice is in US dollars only (17,100.00 at 83.45), IGST 0%, with the words "Supply meant for
export under bond or letter of undertaking without payment of integrated tax" and the LUT's ARN and date.

Questions for you:
1. Should the export invoice also show the rupee value (14,26,995.00), the country of destination and the
   delivery address? It shows the port of discharge and the buyer's city only.
2. Before an IRN is recorded the invoice prints "IRN not yet registered". Is an invoice ever handed over in
   that state?

---

## 14. Built in g38, not yet seen by the accountant

These are choices the code makes and says. Each is to be confirmed or corrected; the figures are settings
marked "not confirmed" until the Controller confirms them.

**Labour welfare fund (Maharashtra).** 25 (employee) and 75 (employer) a half-year from 18 March 2024, under
the MLWF (Amendment) Act 2024, recalled from compliance summaries; the Gazette was not seen. Confirm the
figures, the day and the Act's number. Before it: 6 or 12 and 18 or 36, by wages. Also: is the half-year
deducted in June and December, or on those months' wages paid in July and January?

**Statutory bonus.**
- Paid leave counts as days worked (s.14, through the slip's paid days); lay-off and maternity days do not
  (they are unpaid days here). Confirm both.
- Wages counted are basic and DA within the calculation ceiling, and only months within 21,000; eligibility
  is judged month by month, not on the year's average.
- The payout is in no levy's base: confirm it is outside PF basic wages and ESI wages.
- Payment within eight months of the year's close (s.19): the statement shows "pay by" 30 November, but a
  later payout is not refused.
- Allocable surplus and set-on and set-off (ss.15-16) are not worked out; the per cent above the least is
  typed by the Controller.

**Gratuity.** 15/26 of basic and DA per counted year (s.4(2)); the 4.81% provision is that arithmetic, not
a notified rate, and understates once wages rise. No actuarial valuation (AS 15 / Ind AS 19). The ceiling
is a constant (O551).

**MSME interest (s.16).**
1. Days of interest: the day after the due day through the day of payment, both counted; 365 days a year.
2. Monthly rests are counted from the first day of interest, not by calendar month.
3. A bank rate changed during the delay applies from its own day.
4. "Bank rate" is the Reserve Bank's Bank Rate, not the repo rate.
5. Terms longer than 45 days are capped at 45 from acceptance, not treated as no agreement (15 days).
6. The payment terms on the bill are taken as the agreement in writing.
7. A payment goes to principal, oldest part first, never to interest first.
8. Interest paid to a supplier is not recorded, so s.22's "interest paid" reads "not recorded".
9. A debit note, tax deducted, a prepayment drawn or a discount settles its part on its own day.
10. Whether s.15 reaches a micro or small supplier that is only a trader is not asked.

**Reverse charge.**
1. The self-invoice is dated the day the bill posts, not the day of receipt, and is raised by whoever may
   post the bill.
2. The order in which credit is applied (s.49(5), s.49A, Rule 88A), the split of IGST credit and Rule 86B's
   1% in cash are left to the portal.
3. 3.1(a) + 3.1(b) is read as the whole of the tax credit may set off; interest and late fee are not in it.

**E-way bills for lots and job work.**
1. Portal sub-supply type 9 ("SKD/CKD/Lots") for each consignment of an invoice sent in lots, every lot but
   the last on its delivery challan and the last on the invoice (Rule 55(5)(b), (d)); for an export in lots it
   replaces sub-type 3. Confirm against the portal's current masters.
2. A lot's need of an e-way bill is judged by the lot's own value against the limit (Rule 138(1)), not the
   whole invoice's. Confirm.
3. Rule 138(1)'s third proviso is read as where the goods go: a job worker registered in another state taking
   goods at works inside this state is said in the bill's reason as not required. Confirm.
4. Rule 55(5) has the invoice issued before the first lot leaves; this plant ships, then invoices (O559).

## 15. Decided as the law requires, 13 December 2026: for you to confirm

The owner left these to what the law requires. Each is built that way now; each is a reading of the law you may
know better. Where your practice differs, say so and it changes.

**Provident fund: administration charge and EDLI (O536).** Section 7's question 2, answered: the system now works
both out. The administration charge is 0.50% of the month's EPF wages, at least 500 a month; EDLI is 0.50% of the
month's EDLI wages (EPF wages up to the ceiling); EDLI's own administration charge is taken as nil. Each is worked
on the month's totals as the ECR files them, rounded to the rupee once, as we understand the portal works the
challan; it is booked into the employer's provident fund share's expense and liability accounts, so PF payable
equals the challan. On section 7's figures (EPF wages 5,75,500, EDLI wages 2,10,000) that is 2,878 and 1,050. The
rates are dated figures from 1 June 2018, loaded with their sources and waiting for your confirmation on the
Statutory figures screen; no pay run posts until they are confirmed. *Confirm:* the rates and the least a month;
that the portal rounds each to the rupee on the totals; that EDLI's administration charge is nil.

**GSTR-2B: how far back the match reads (O621).** A supplier may file last year's invoice late. The match now reads
the previous GST year's bills and statements as well as this year's, so a March invoice filed in May pairs with its
bill. A bill never shown in any 2B is listed as waiting until 30 November after the end of its GST year (CGST
s.16(4)), and after that it is no longer listed and the match says how many lapsed. The match does not know when
the annual return was filed, which can end the window sooner. *Confirm:* 30 November is the date you work to.

**TDS and TCS challans: the amount on the counterfoil (O634).** A challan now records the amount the bank's
counterfoil shows. When the deductions waiting add up to it, they are all marked paid. When they do not, only those
booked by the day the bank paid are marked paid (a bill entered after paying waits for the next challan). When
neither adds up, the challan is refused and the screen lists each deduction with the day it was booked. *Confirm:*
this matches how you reconcile a challan, and what you would do with a deduction booked after the bank paid.

**ITC-04: losses at the job worker by their date (O663).** A loss now counts from its own date: work that came back
before a loss is reported in full against its challan, and a loss dated in a later period no longer changes an
earlier period's return. A loss withdrawn after its period stays on that period's return, and its withdrawal appears
on the later period's, negative, on the day it was withdrawn, as a voided receipt already does. *Confirm:* reporting
a withdrawn loss as a negative row in the later period is how you would correct it.

**Sales price clauses revised after billing (O642, the owner's decision).** When an index value is revised after
the variation bill, billing the window again bills the difference (a rise) or credits it (a fall) against the
latest invoice that has enough left to credit. A return goes back at the value now known for its delivery's day.
Nothing here needs your answer; it is listed because it changes what an invoice for a past month can carry.

**GSTR-3B: a month whose credit notes are more than its sales (built 25 December 2026).** A credit note declared
in a month's return reduces that month's output tax (CGST Act s.34(2)). Where a month credits more than it sells
under a head, table 3.1(a) comes out below nil. Illustration: 1,00,000 sold within the state in October and
credited in full in November, with 20,000 sold to another state in November, makes November's 3.1(a) taxable
value -80,000.00, IGST 3,600.00, CGST -9,000.00, SGST -9,000.00. The set-off pays the 3,600.00 IGST, pays nil
CGST and SGST, and carries 9,000.00 under each head against that same head's output tax of the months after, as
we understand the portal's negative liability statement carries it; table 6.1 shows what is brought and carried.
3.1(a) itself is shown as the documents net it, below nil, and the return warns so whenever it happens
(returns._below_nil; the carry is setoff.carry). The system builds no GSTR-3B file: the figures are typed into
the portal. What was read here does not settle what 3.1(a) takes: GSTN's FAQ on GSTR-3B says such values arise
from credit notes, and the negative liability statement lets a negative liability be entered and carried, but
the advisory itself could not be opened from here. *Decide:* whether 3.1(a) is entered below nil, or at nil with
the excess entered in the negative liability statement. *Confirm:* that the excess is set first against the same
month's 3.1(b) tax under the same head, then carried head by head (CGST against CGST only) and used against the
next months' output tax before any credit or cash. The same holds for 3.1(b) below nil.

**GST set-off: five readings built 24 and 25 December 2026.** The monthly set-off (gst/setoff.py) and the
recording of a filed GSTR-3B (gst/returns.py) were built on these readings; each is a place your practice may
differ. *Confirm* each:
1. A month whose credit taken back is more than its credit taken (4(C) below nil) adds the excess to table 6.1's
   tax payable, and it is paid from IGST credit first under Rule 88A like any other output tax, rather than
   netted head by head against the credit brought forward.
2. A month whose only tax payable is that excess reversal is not a nil return for the late fee (s.47).
3. Interest on that excess, paid late, is worked under s.50(1). Interest under s.50(3) on credit wrongly taken
   and used is not worked at all yet (O743).
4. A filing is refused while the month before's return of the same kind is unrecorded (s.39(10), s.37(4)); the
   first filing recorded here may be any month whose month before has no posted document in these books.
5. Once set-offs are made in these books, a GSTR-3B is recorded as filed only after its month's set-off (s.39(7)).

**Wave 3, built 26 and 27 December 2026: readings for you to confirm.** GST figures as dated rows, the TDS charges
and the statutory calendar, GSTR-9 and 9C, Form 26AS, free samples, brokers' TDS, Schedule II depreciation, vendor
bank files, export papers and export incentives were built on these readings. Each takes the reading the text
supports, and each figure is a dated row, so another answer is a new row, not a release. *Confirm* each, or say how
your practice differs:
1. The rate for HSN 6305 (woven polypropylene sacks) after the September 2025 rate changes: no row is seeded, and
   the plant enters it once you confirm it. (O957)
2. The e-invoice 30-day reporting limit is read against turnover of 10 crore from 1 April 2025. Whether the plant
   is at or above it is not known here, so it stays a warning; tell us which. (O957)
3. The GSTR-3B late-fee ceiling is read at the return's due date, under Notification 19/2021-CT "for the tax period
   June 2021 onwards". (O957)
4. An e-way bill may be extended within 8 hours either side of its expiry: that is the portal's practice, not Rule
   138(10)'s text. (O957)
5. Interest under s.201(1A) for "every month or part of a month" counts the law's months from the start day (31
   January to 28 February is one month), with TRACES' calendar-month count shown beside it. Which count does the
   department's demand follow? (O958)
6. The Income-tax Act 2025 renumbers the sections from 1 April 2026; the rows keep the 1961 Act's numbers as their
   source. Which numbers should a challan and the screens name from that day? (O958)
7. The s.234E fee is booked to the section's TDS payable and paid on that section's challan, as the tax is. Should
   it carry its own payable account and minor head? (O958)
8. ESI is due by the 15th from the day the regulation 31 amendment took effect, and Maharashtra's professional tax
   is paid monthly above a yearly liability band; both are read as their source rows state them. (O958)
9. The GSTR-9 JSON field names follow the offline tool's published schema as read; they need checking against the
   current offline tool before the first upload. (O959)
10. GSTR-9C table 5C (unadjusted advances at the start and end of the year) needs advances split by year, which is
    not kept, so it is listed under "not kept". Is that acceptable, or must advances be kept by year? (O959)
11. A Form 26AS entry booked P (provisional, a government deductor's until its PAO verifies) is treated as credited
    and matched to the customer's deduction, as TRACES' legend credits it. Should a P entry confirm a deduction, or
    wait for F? (O960)
12. Free samples under s.17(5)(h): stock bought from several purchases at different heads or rates is reversed at
    the latest bill on or before the delivery's day; goods made here at the item's own GST rate, not the credit
    their inputs brought (possibly IGST); a drop-shipped sample billed in part, or at another quantity, at the bill
    line's rates on the receipt's full cost. Which measure and head does the law want? (O961)
13. Interest on a broker's 194H runs from the broker bill's day, taken as the day the sum is credited. If accruing
    the commission to brokerage payable as each invoice posts is a credit under the s.194H Explanation, the
    deduction at the bill is late from the invoice's day. Which day starts it? (O962)
14. Schedule II Part C's classes, lives and NESD marks were loaded from memory of the text, unconfirmed, because
    the official pages could not be opened from here, and extra shift is marked only on general plant and
    machinery, though Part C's note reads as every class not marked NESD. Confirm each class and life against the
    official Schedule II. (O963)
15. "Up to the date of sale" is read as depreciation to the day before the sale, and a part month is pro rata by
    the days in that month, not days over 365. (O963)
16. The 2014 transitional rule (an asset whose remaining life was nil on 1 April 2014 goes to retained earnings) is
    not applied to assets brought in at go-live. (O963)
17. Where a year's assets in one category stood on different residuals, the notes print the highest residual as a
    percentage of cost, with every justification kept. Is that enough under Part A(3), or should each asset, or
    each residual, be listed? (O963)
18. RTGS takes no transfer below 2,00,000 rupees, from 1 April 2013 (RBI RTGS System Regulations, 2013); NEFT has
    no floor or ceiling. Not checked against rbi.org.in from here. (O964)
19. FEMA realisation: only the nine months of regulation 9(1) (FEMA 23(R)/2015-RB) are loaded, unconfirmed. Should
    the RBI's extended periods be loaded as rows, and does "date of export" mean the shipping bill's date (taken
    here), the let-export order or the bill of lading? (O954)
20. A credit note after an IGST refund claim is lodged lowers what the invoice has claimed ("Claimed back now") and
    keeps the figure claimed. Must the plant tell customs, or repay the refund? (O954)
21. SEZ supplies on payment of IGST are refunded by RFD-01, not by the shipping bill, and are not covered: the
    claim takes only shipping bills. Should they be? (O954)
22. A supplementary debit note on an export made on payment of IGST has no shipping bill and is not claimed under
    rule 96, so its IGST stays on the buyer's account. Is it refunded by RFD-01, and under which head, or is it the
    plant's cost, or recoverable from the buyer? Until you say, the buyer reads overdue under FEMA for it. (O953)
23. The RoDTEP rate (Appendix 4R) and the All Industry Rate of drawback for woven polypropylene sacks (63053300,
    6305 33), with their per-kg caps, are the accountant's to enter; the demo's 1.40% and 1.20% are placeholders.
    (O955)
24. An Advance Authorisation's export obligation is 18 months, and EPCG's six times the duty saved within six
    years, half in the first four; both are loaded unconfirmed. Name the FTP 2023 and Handbook paragraphs. (O955)
25. Drawback is refused on a shipping bill filed under an Advance Authorisation, and RoDTEP is allowed on one. Does
    RoDTEP on such exports still apply, and between which dates? (O955)
26. RoDTEP is rounded to the rupee, as drawback is under Customs Act s.154A. (O955)
27. EPCG's "duties, taxes and cess saved" counts the IGST foregone as well as basic duty and SWS. (O955)
28. A free sample's delivery challan reads "Free sample: no consideration" and "Goods sent free of cost as samples,
    not for sale: no consideration is charged and no tax invoice is issued. Not a supply; moved under this delivery
    challan, rule 55(1)(c) of the CGST Rules, 2017." Is this the wording wanted, and is rule 55(1)(c) the clause to
    cite? (O849 is fixed with it.) (O956)

## 16. Income tax on salary, built 19 December 2026: for you to confirm

Section 392 of the 2025 Act (192 of the 1961 Act) was not built until now (O716): no slip deducted income tax.
Each slip now deducts it, owed into TDS on salary payable (2480) and paid over by the 7th with the other
statutory dues. These are the readings it is built on; each is yours to confirm or correct.

**The schedules (People > Salary tax).** One per regime for tax year 2026-27, loaded unconfirmed from
statutory/salary_tax.csv; no run posts until you confirm them. A schedule stands until the next replaces it: a
run in a tax year whose rates are not entered yet is worked at last year's, so wages are not stopped, and the
year's later months correct the tax once the new schedule is confirmed; go_live_check says when last year's
stands. The new regime: nil to 4 lakh, 5% to 8, 10% to 12, 15% to 16, 20% to 20, 25% to 24, 30% above;
standard deduction 75,000; rebate up to 60,000 for income up to 12 lakh, and just above 12 lakh the tax is at
most the income over it. The old regime: nil to 2.5 lakh, 5% to 5, 20% to 10, 30% above; standard deduction 50,000;
rebate up to 12,500 to 5 lakh. Surcharge 10%, 15%, 25% (and 37% in the old regime) above 50 lakh, 1 crore,
2 crore (5 crore), relieved at each edge; cess 4%. These came from secondary sources (the official pages would not
open from here): Budget 2026 left the 2025-26 rates unchanged. Tax year 2027-28's schedule is entered when the
Finance Act 2027 sets it, before April's run if it can be. *Confirm:* every figure, and the sections the source names.

**The month's estimate.** Each month: the year's salary is what was paid in the year (here, by a previous employer,
and by the old payroll at a mid-year go-live), this month's, and each month left at the regular salary standing on
its first day (a rise entered ahead is counted from its month; piece work, overtime and one-off payments are
counted only as they are paid). The year's tax on that, less what was deducted in the year everywhere, is spread
over the months left, this one too, to the rupee. A leaver's last slip projects nothing. A bonus is salary;
a reimbursement is not (each pay component says which). Worked by hand for nine cases (a 1,10,000 salary deducts
3,900 a month; 2,00,000 deducts 24,375; a 1,00,000 March bonus on the 1,10,000 makes March 42,120).
*Confirm:* this is the estimate you want each month, and that rounding each month's share to the rupee (not the
year's tax to ten rupees) is acceptable.

**Without a PAN.** Tax due from someone with no PAN on file is deducted at the higher of the average rate and 20%
(the 2025 Act's successor to 206AA); go_live_check names everyone in service without one. *Confirm:* the rule, and
that 20% of the year's taxable salary is the figure you would use.

**The regime and the old regime's deductions (People > Tax years).** The new regime unless the person chose the
old, once a year: a slip of the year posted fixes it. Under the old regime the deductions and exemptions you have
verified for the year (80C, HRA, professional tax among them) are entered as one figure; the system does not work
them out from the person's declarations. *Confirm:* one verified figure is how you want the old regime handled.

**Vendors' TDS at a mid-year go-live (O715).** A vendor's year under 194C or 194Q now counts what the old books
credited them earlier in the financial year (the tds_year_to_date import): under 194C an old 90,000 left untaxed and
a new 20,000 pass the year's 1,00,000, and tax is deducted on the whole 1,10,000, 2,200, once; 194Q's 50 lakh counts
from what the old books credited. Before this the year started at go-live and both were under-deducted. Not needed
at a 1 April go-live. *Confirm:* that catching the old books' untaxed part up on the first bill past the threshold
is how you want it, rather than in the old books.

**The quarter's statement and each person's year (O717).** A deposit of tax on salary is recorded on Statutory
remittances with its challan's BSR code, serial number and date from the bank's counterfoil, and is refused
without them. *Salary tax statement* lists a quarter's deductions month by month, with the person, their PAN (or
PANNOTAVBL), the salary the slip paid, the tax and the challan that paid that month over; it is named for the
period (Form 24Q before 1 April 2026, Form 138 from it) and carries the TAN. *Tax year statements* gives each
person's year as their certificate's Part B and the fourth quarter's annexure read it: salary here and elsewhere,
deductions, taxable income, the year's tax, and what was deducted here and elsewhere. Both are working lists, as
the vendors' quarter's list is (section 11, question 3), not the file the return utility takes. *Confirm:* that
these are what your preparer needs, and that the certificate (Form 16, Form 130 from 1 April 2026) can be
prepared from them. Part A comes from TRACES. The system prints Part B (O718): the Payroll Officer prints any
person's from *Tax year statements*, and each employee reads their own year and prints their own Part B under
*My tax year*, with no sight of anyone else's.

## Decisions waiting on the register that touch these outputs

**O448. A goodwill credit of part of an invoice, then all the goods come back.** An invoice of 1,000; a
goodwill credit note of 600 is given; later the customer returns every item. Today the system refuses the
return's credit note ("has 400 left to give back") and with it the goods' return. Should the return give back
the remaining 400, or give back nothing more and only take the goods in? (Where the goodwill credit was for the
whole 1,000, it is already decided: the goods come back and nothing more is credited.) The same question
stands for a purchase bill.

**O449. E-way bill for goods shipped to a third party.** See section 6.

**O494. A charge line entered with no tax.** A freight or packing charge whose master says it carries GST can
be put on an order with its taxes left empty, and it then posts untaxed; an item line in the same state is
refused. Illustration (the reviewer's numbers): freight 5,000 at 18% entered with no tax leaves 900 of GST off the invoice and off GSTR-1.
Should a charge that declares GST be refused when entered with none, as an item is, or is a deliberate "no
tax" on a charge something you need?

**O500. MSME bills with no terms.** See section 12.

## What the reviewer could not check at all

- Any format against the government's current published specification; there was no access to one.
- The e-way bill, the export e-invoice, a TDS deduction and challan, ITC-04 with content, and a 2B match
  against a real statement: the demo plant cannot produce them.
- Credit notes, debit notes, B2C sales, advances, reverse charge, SEZ supplies and nil-rated or exempt
  supplies: September's demo documents contain none, so those tables of GSTR-1 and 3B are untested here.
- Part months, leavers, unpaid leave, a second pay run in a month, and anyone over 58: the demo's posted pay
  run has none.
- Labour welfare fund: the register is empty in the demo.
