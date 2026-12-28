"""Fix D: a CategoryLife moved to another category is asked of the category it leaves as well."""
import pathlib

p = pathlib.Path("/home/user/work/w3-acct/apps/assets/schedule_ii.py")
s = p.read_text()

old_refuse = '''    def _refuse_once_charged(self, since, doing):
        """`doing` refused when an asset following the category is charged for a month from `since`."""
        assets = list(following_assets(self.category))
        lock_rows(*assets, refresh=False)
        charged = last_charged(assets, since)'''
new_refuse = '''    def _refuse_once_charged(self, since, doing, categories=None):
        """
        `doing` refused when an asset following any of `categories` (its own, if none are named) is charged for a
        month from `since`. Their assets are held in one call, in key order, whichever category each follows.
        """
        assets = {asset.pk: asset for category in (categories or [self.category])
                  for asset in following_assets(category)}
        assets = [assets[pk] for pk in sorted(assets)]
        lock_rows(*assets, refresh=False)
        charged = last_charged(assets, since)'''
assert s.count(old_refuse) == 1
s = s.replace(old_refuse, new_refuse)

old_edit = '''        if self.pk:
            before = CategoryLife.objects.get(pk=self.pk)
            if (before.category_id, before.applies_from, before.life_months) != (
                    self.category_id, self.applies_from, self.life_months):
                self._refuse_once_charged(min(before.applies_from, self.applies_from),
                                          f"{before} is not changed")'''
new_edit = '''        if self.pk:
            before = CategoryLife.objects.select_related("category").get(pk=self.pk)
            if (before.category_id, before.applies_from, before.life_months) != (
                    self.category_id, self.applies_from, self.life_months):
                # Both categories: moved off one, its assets lose a life they were charged at; asked of the new one
                # alone, a life charged at was taken from under them (the w3-acct review, finding 5).
                self._refuse_once_charged(min(before.applies_from, self.applies_from), f"{before} is not changed",
                                          categories=[before.category, self.category])'''
assert s.count(old_edit) == 1
s = s.replace(old_edit, new_edit)

old_delete = '''    @transaction.atomic
    def delete(self, *args, **kwargs):
        self._refuse_once_charged(self.applies_from, f"{self} is not removed")
        return super().delete(*args, **kwargs)


class ShiftWorking(AuditModel):'''
new_delete = '''    @transaction.atomic
    def delete(self, *args, **kwargs):
        # As stored, not as this object was last changed in memory: what the charges read.
        stored = CategoryLife.objects.select_related("category").get(pk=self.pk)
        stored._refuse_once_charged(stored.applies_from, f"{stored} is not removed")
        return super().delete(*args, **kwargs)


class ShiftWorking(AuditModel):'''
assert s.count(old_delete) == 1
s = s.replace(old_delete, new_delete)
p.write_text(s)
print("D applied")
