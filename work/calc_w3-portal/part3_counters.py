"""O875: the demo's counter readings, worked by hand. F-50: 1,000 denier, 10 x 10, 50 cm tubular, no shrink."""
from decimal import Decimal as D

warp = D("10") * D("39.3701") * D("1000") / D("9000")
weft = D("10") * D("39.3701") * D("1000") / D("9000")
gsm = warp + weft
gpm = (gsm * D("50") / D("100") * D("2")).quantize(D("0.0001"))
print("gsm", gsm, "grams a metre (kept at 4 places)", gpm)
first, second = D("1204000"), D("1250000")
moved = second - first
metres = (moved * D("0.0254") / D("10")).quantize(D("0.000001"))
kg = (moved * D("0.0254") * gpm / (D("10") * D("1000"))).quantize(D("0.000001"))
print("LOOM-05 picks moved", moved, "metres", metres, "kg", kg)
# EXT-1: the tape run is not closed, so an extruder reading counts for it (or says why not).
ext_first, ext_second = D("58210.500"), D("58630.250")
print("EXT-1 kg moved", ext_second - ext_first)
# Refusal: a reading lower than the last is refused (went backwards); the demo posts none.
