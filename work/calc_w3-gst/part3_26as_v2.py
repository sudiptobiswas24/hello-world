"""
w3-gst part 3: Form 26AS kept and matched to the TDS customers deducted (sales.CustomerTds), worked by hand. Builds on
part3_26as.py (the predecessor's parser reading of the sample, kept): this adds the design the code follows.

DESIGN
 - A Form26AS is kept whole (text, digest), with its Part I entries (Form26ASEntry, read from the file, never typed).
 - A deductor's TAN is a customer's in the TAN register (gst.DeductorTan: TAN unique, customer, the name 26AS gives).
   Party-side data on the dependent side: sales knows nothing of it. A hand match of an entry whose TAN is no one's
   learns it for the deduction's customer.
 - A match (Form26ASMatch) pairs one entry with one deduction: TAN (its customer's), section (any name the deduction's
   section carries: code, 1961 Act's, 2025 Act's), amount (tax deducted) equal. One live match per entry and per
   deduction (partial unique constraints). Matching confirms the deduction (CustomerTds.confirm) when it was not
   confirmed before; `confirmed_here` records that, so undoing gives back exactly what the match did.
 - Undone, never deleted: undone_on, a reason, who. A deduction matched is not unconfirmed by hand (sales.tds asks its
   keepers), nor reversed (refused while confirmed already).
 - Credited statuses: F (final) and P (provisional: a government deductor's, credited until its PAO verifies). U and
   O are not credited: never matched, listed with why.
 - The current statement of a year is the latest made (File Creation Date, then id): derived, not stored. Keeping a
   later one carries each live match of the year's earlier statements to the same entry (TAN, section, transaction
   date, amount, credited) of the new one; one with no such entry is undone in words ("not in the Form 26AS made on
   15 Feb 2027") and its deduction unconfirmed where the match confirmed it. Then the new statement is matched.
 - A statement is deleted only while nothing was matched on it and its keeping undid nothing (superseded_by).

REFUSALS FIRST (each with the words the test expects)
 R1 not a 26AS: no PART-I line                              -> "This is not Form 26AS as TRACES gives it"
 R2 another PAN (file AAACX9999X, company AAACN1234F)       -> "for PAN AAACX9999X; the company's is AAACN1234F"
 R3 the file's year 2025-26, asked 2026-27                  -> "is for 2025-26, not 2026-27"
 R4 a transaction of 31-Mar-2026 in 2026-27                 -> "line 8: 31-Mar-2026 is not in 2026-27"
 R5 a deductor's TAN MUMU1234E                              -> "line 6: 'MUMU1234E' is not a TAN"
 R6 an amount 1OO.00                                        -> "line 8: '1OO.00' is not an amount"
 R7 the same file again                                     -> "This file was kept on"
 R8 nothing in Part I                                       -> "no tax deducted in Part I"
 R16 a deductor's total 3,500.00 against lines of 2,500.00  -> "line 6: ULTRA CEMENT LIMITED's total deducted is 3500.00; its lines come to 2500.00"
 R9 hand match: section differs (194C entry, 194Q deduction) -> "the entry is under 194C; the deduction under 194Q"
    amount differs (1,500.00 entry, 1,000.00 deduction)      -> "the entry deducted 1500.00; the deduction 1000.00"
    TAN another customer's                                   -> "TAN MUMU12345E is Ultra Cement's, not Godavari's"
 R10 entry already matched / deduction already matched       -> "is matched to"
 R11 an entry booked U                                       -> "booked U (unmatched: the deductor's challan does not match its statement)"
 R12 undo without a reason; undo twice                       -> "Say why the match is undone." / "was undone on"
 R13 deduction matched: unconfirm by hand refused            -> "matched to line 8 of the Form 26AS made on 20 Nov 2026: undo the match instead"
     reverse refused (confirmed)                             -> "Form 26AS shows it"
 R14 matching a superseded statement                         -> "superseded by the one made on 15 Feb 2027"
 R15 deleting a statement with matches                       -> "has matches"
 R17 TAN register: a TAN mapped to a customer with live matches through it is not moved or deleted
                                                             -> "undo them first"
"""
import datetime
from decimal import Decimal

D = Decimal
d = datetime.date

# The sample file (part3_26as.py SAMPLE): Part I entries as read, (line, TAN, section, date, status, deducted).
entries = [(8, "MUMU12345E", "194Q", d(2026, 6, 15), "F", D("1000.00")),
           (9, "MUMU12345E", "194Q", d(2026, 7, 10), "F", D("1500.00")),
           (10, "MUMU12345E", "194Q", d(2026, 8, 12), "U", D("1000.00")),
           (13, "HYDG01234B", "194C", d(2026, 9, 5), "F", D("4000.00"))]
# Deductor totals: Ultra 1000 + 1500 + 1000 = 3500.00; Godavari 4000.00 (as the file says).
assert sum(e[5] for e in entries if e[1] == "MUMU12345E") == D("3500.00")

# The books: CustomerTds recorded on invoices of 15,00,000 to each customer, invoiced 1 Jun 2026.
customers = {"ULTRA": "Ultra Cement", "GODAVARI": "Godavari Fertilisers"}
books = [("T1", "ULTRA", "194Q", D("1000.00"), d(2026, 6, 15)),
         ("T2", "ULTRA", "194Q", D("1500.00"), d(2026, 7, 12)),
         ("T3", "ULTRA", "194Q", D("1000.00"), d(2026, 8, 12)),
         ("T4", "GODAVARI", "194C", D("4000.00"), d(2026, 9, 5)),
         ("T5", "GODAVARI", "194C", D("2000.00"), d(2026, 9, 20))]
CREDITED = {"F", "P"}


def match(entries, books, register, taken_entries=(), taken_books=()):
    used_e, used_b, pairs = set(taken_entries), set(taken_books), []
    for e in sorted(entries, key=lambda e: (e[3], e[0])):
        if e[0] in used_e or e[4] not in CREDITED or e[1] not in register:
            continue
        cands = [b for b in books if b[0] not in used_b and b[1] == register[e[1]] and b[2] == e[2] and b[3] == e[5]]
        if not cands:
            continue
        best = min(cands, key=lambda b: (abs((b[4] - e[3]).days), b[0]))
        used_e.add(e[0])
        used_b.add(best[0])
        pairs.append((e[0], best[0]))
    return pairs


# 1. Only Ultra's TAN is registered: lines 8 and 9 match T1 and T2; line 10 is U; line 13's TAN is no customer's.
register = {"MUMU12345E": "ULTRA"}
pairs = match(entries, books, register)
print("1 auto:", pairs)
assert pairs == [(8, "T1"), (9, "T2")]
credited = sum(e[5] for e in entries if e[4] in CREDITED)
matched = sum(e[5] for e in entries if e[0] in {p[0] for p in pairs})
print("  credited", credited, "matched", matched)   # 6500.00, 2500.00
assert (credited, matched) == (D("6500.00"), D("2500.00"))
# 26AS side unmatched: 10 (not credited, U) 1000.00; 13 (TAN no customer's) 4000.00
# books side unmatched: T3 1000, T4 4000, T5 2000 = 7000.00
not_in_26as = sum(b[3] for b in books if b[0] not in {p[1] for p in pairs})
print("  books not in 26AS", not_in_26as)
assert not_in_26as == D("7000.00")

# 2. Hand match line 13 to T4: TAN HYDG01234B learned for Godavari; section 194C = 194C, 4000.00 = 4000.00.
register["HYDG01234B"] = "GODAVARI"
pairs.append((13, "T4"))
matched = sum(e[5] for e in entries if e[0] in {p[0] for p in pairs})
not_in_26as = sum(b[3] for b in books if b[0] not in {p[1] for p in pairs})
print("2 after the hand match: matched", matched, "books not in 26AS", not_in_26as)   # 6500.00, 3000.00 (T3 + T5)
assert (matched, not_in_26as) == (D("6500.00"), D("3000.00"))

# 3. Matching again finds nothing more (no entry or deduction claimed twice).
assert match(entries, books, register, [p[0] for p in pairs], [p[1] for p in pairs]) == []

# 4. Two deductions of 1,000.00 by Ultra under 194Q (T1 15 Jun, T1b 16 Jun), one entry of 1,000.00 on 15 Jun:
#    T1 (0 days off) takes it, T1b stays "not in 26AS".
books_b = books + [("T1b", "ULTRA", "194Q", D("1000.00"), d(2026, 6, 16))]
pairs_b = match(entries, books_b, {"MUMU12345E": "ULTRA"})
assert (8, "T1") in pairs_b and "T1b" not in {p[1] for p in pairs_b}
print("4 one entry, two equal deductions:", pairs_b)

# 5. Undo T1's match ("Deductor revised its return"): T1 unconfirmed (the match confirmed it); line 8 free; matching
#    again takes it again (a new match; the undone one stays, undone).
# 6. T4 confirmed by hand on 1 Oct before the statement: its match does not confirm it (confirmed_here False), and
#    its undo leaves it confirmed (on 1 Oct, as the person said).

# 7. A later 26AS of the year, made 15-02-2027, without line 9 (Ultra's 1,500 revised away) and with line 10 now F:
later = [(8, "MUMU12345E", "194Q", d(2026, 6, 15), "F", D("1000.00")),
         (9, "MUMU12345E", "194Q", d(2026, 8, 12), "F", D("1000.00")),
         (12, "HYDG01234B", "194C", d(2026, 9, 5), "F", D("4000.00"))]
carried, undone = [], []
for e_line, b in pairs:
    old = next(e for e in entries if e[0] == e_line)
    new = [e for e in later if (e[1], e[2], e[3], e[5]) == (old[1], old[2], old[3], old[5]) and e[4] in CREDITED
           and e[0] not in {c[0] for c in carried}]
    (carried.append((new[0][0], b)) if new else undone.append((e_line, b)))
print("7 carried:", carried, "undone:", undone)
assert carried == [(8, "T1"), (12, "T4")] and undone == [(9, "T2")]
# then the new statement is matched: its line 9 (12 Aug, F, 1,000.00) takes T3 (12 Aug).
more = match(later, books, register, [c[0] for c in carried], [c[1] for c in carried])
print("  matched after carrying:", more)
assert more == [(9, "T3")]
# T2 1,500.00 unconfirmed, "not in the Form 26AS made on 15 Feb 2027"; books not in 26AS: T2 1500 + T5 2000 = 3500.00
left = sum(b[3] for b in books if b[0] not in {c[1] for c in carried + more})
print("  books not in 26AS:", left)
assert left == D("3500.00")
# Matched on the later statement: 1000 + 4000 + 1000 = 6000.00 = all it credits.
assert sum(e[5] for e in later) == D("6000.00")
