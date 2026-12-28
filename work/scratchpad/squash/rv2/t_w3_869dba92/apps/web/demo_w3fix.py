"""
The demo's wave 3 fixes to manufacturing (part 1), called from load_demo by one line, where the atta design is made.

- O822: a print design's approval is the customer's artwork in sales, not a date typed on the design. Konkan Agro
  Foods' atta sack carries its artwork, v1 sent 41 days ago and approved by their purchase head the next day; the
  design D-ATTA25 names it, and reads approved (and the press's planning reads it ready) from that version.
"""

from django.apps import apps


def load(day, design, bag):
    """`day(offset)` is load_demo's calendar; `design` the atta print design, `bag` the atta sack it prints."""
    M = apps.get_model
    artwork = M("sales.Artwork").objects.create(customer=design.customer, item=bag, title=design.name)
    version = M("sales.ArtworkVersion").objects.create(
        artwork=artwork, changes="Wheat sheaf in two colours, as agreed at the plant visit",
        file_reference=design.artwork_reference)
    version.send(on_date=day(-41))
    version.decide(True, "V. Joshi, purchase head", on_date=day(-40))
    design.artwork = artwork
    design.save(update_fields=["artwork", "updated_at"])
