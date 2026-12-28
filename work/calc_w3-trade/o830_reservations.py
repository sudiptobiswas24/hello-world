# O830 as tests_reservations' ReorderSeesReservationsTests set it: 30 kg on the shelf, 25 reserved for a confirmed
# order still to ship (committed 25), rule minimum 20, target 100, nothing on order or requisitioned.
from decimal import Decimal as D
shelf, reserved, committed, on_order, requisitioned, minimum, target = D(30), D(25), D(25), D(0), D(0), D(20), D(100)
available = shelf - reserved
projected = shelf + on_order + requisitioned - committed
print("before the order: projected", shelf, "suggests", shelf < minimum)
print("on hand shown (fixed)", shelf, "projected", projected, "suggests", projected < minimum)
print("shortfall", target - projected, "suggested", target - projected)
print("row foots (fixed):", shelf + on_order + requisitioned - committed == projected)
print("row foots (old, on hand = available", available, "):", available + on_order + requisitioned - committed, "vs", projected)
