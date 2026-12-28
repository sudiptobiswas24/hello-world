"""
Part 3 of w3-portal: the wave 2 platform rows (O855-O877). Every expected number in the tests, worked here.
Refusals first in each table. Run: python3 part3_scenarios.py
"""
from datetime import date, datetime, timedelta
from decimal import Decimal as D

def money(x):
    return x.quantize(D("0.01"))

print("== O856/O857 one unread notification a person a key ==")
# Refusals: a second unread under one key (made by two notify() at once, or by marking an old one unread beside a
# newer unread) is refused by the database; marking unread refused in words when a newer one is unread.
# Race: two notify(user, 'Invoices overdue: 4', key='check:overdue') at once -> 1 row, both calls done.
rows_after_race = 1
print("race rows", rows_after_race)
# Mark-unread: n1 read ('Invoices overdue: 3', 1 Apr), n2 unread ('Invoices overdue: 4', 2 Apr) under one key:
# DELETE n1/read/ -> 400, n1 still read, unread under key = 1 (n2).
print("unread under key after refused mark-unread", 1)
# Mark n2 read, then n1 unread -> allowed; next notify updates n1 (the only unread) to the new count 5.
print("notify after: updates n1 to 'Invoices overdue: 5'; rows under key", 2)
# Migration: user u has 3 unread under check:overdue (ids 1,2,3 created 1,2,3 Apr) -> keeps 3, deletes 1 and 2.
print("migration keeps newest unread of 3 ->", 1)

print("== O867 a morning check told once a plant's day ==")
# Day 1 run: 'Invoices overdue: 4' told (new). Read at 09:00. Run again 11:00 (count 4): nothing new, 1 row.
# Run again 11:00 with count 5: still nothing new (once a day), 1 row; the home page inbox shows 5 live.
# Day 2 run (count 5): new unread 'Invoices overdue: 5', 2 rows under the key.
# Unread from day 1 (not read) and run day 2: updated, 1 row.
day1_rows, rerun_rows, day2_rows = 1, 1, 2
print(day1_rows, rerun_rows, day2_rows)
# Kolkata: a notification made 1 Apr 23:00 IST (17:30 UTC) and read; run 2 Apr 06:00 IST (1 Apr 00:30 UTC): new day
# in the plant -> told again. UTC date of both is 1 Apr: a .date() of UTC would wrongly skip it.
made = datetime(2026, 4, 1, 17, 30)   # UTC
run = datetime(2026, 4, 2, 0, 30)     # UTC
ist = timedelta(hours=5, minutes=30)
print("plant days", (made + ist).date(), (run + ist).date(), "UTC days", made.date(), run.date())

print("== O858 read notifications kept 90 days ==")
KEEP = 90
today = date(2026, 6, 30)
cut = today - timedelta(days=KEEP)
print("cut", cut)  # 2026-04-01: read before 1 Apr removed; read on 1 Apr kept
cases = [("read 31 Mar", date(2026, 3, 31), True), ("read 1 Apr", date(2026, 4, 1), False),
         ("unread from 1 Jan", None, False)]
for name, read_on, gone in cases:
    removed = read_on is not None and read_on < cut
    assert removed == gone, name
    print(name, "removed" if removed else "kept")

print("== O859 paging 50 a page ==")
total = 120
pages = -(-total // 50)
print("pages", pages, "page 3 rows", total - 100, "label 101-120 of 120")

print("== O860 replayed code ==")
# The code of step s taken once; the same code again in the same 30 s: 'Code already used'; failures counted 1.
print("history:", ["code_asked", "signed_in Password and code", "failed Code already used"])

print("== O864 approvals counted in one query ==")
print("queries same for 1 stage and 3 stages")

print("== O870 header change past a stage (EUR order) ==")
qty, price = D("4000"), D("100.00")
eur_total = qty * price
r1, r2 = D("1.20"), D("1.30")   # EUR from 1 Mar 2026, from 15 Mar 2026
b1, b2 = money(eur_total * r1), money(eur_total * r2)
stage2 = D("500000.00")
print("EUR total", eur_total, "base 2 Mar", b1, "base 16 Mar", b2, "stage 2 from", stage2)
assert b1 < stage2 <= b2
# Refused: date 2 Mar -> 16 Mar (480,000.00 -> 520,000.00) crosses stage 2: refused, date stays 2 Mar.
# Stands: date 2 Mar -> 10 Mar (rate 1.20 still): 480,000.00.
print("10 Mar base", money(eur_total * r1))

print("== O871 confirmed before a stage existed ==")
b = D("50000") * D("12.00")
print("order", b, ">= stage 2", stage2, "-> status not_required, no stage lines")
# A draft of the same 6,00,000.00: stage 1 names no amount (asked of every order, review F3) and stage 2 from
# 5,00,000.00, so it awaits both: Sales head, then Credit. (First written as Credit alone: my reading, not the code.)
print("draft", b, "awaits", ["Sales head", "Credit"])

print("== O855 export rows compared with the list ==")
# Invoices list: 2 rows, totals 1180.00 and 2360.00. Typed rows [['INV-X', {'n': '999.00'}]] -> refused.
# A row of the list sent twice, or one left out -> refused. As read -> written, About says 'Read from'.
print("refused: 999.00 not 1180.00")

print("== O865 bulk in requests of 25 ==")
chosen = 60
per = 25
print("requests", -(-chosen // per), "progress 25 of 60, 50 of 60, 60 of 60")

print("== O866/O868 rules and their people ==")
print("O866: follow_up_login a Store Keeper who may not read leads -> refused at save, beside follow_up_login")
print("O868: maker loses sales.change_lead -> the next lead saved is not set; run kept refused")
