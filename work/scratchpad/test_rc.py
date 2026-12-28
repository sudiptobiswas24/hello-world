    def test_the_dealers_list_is_kept_and_is_nobodys_default(self):
        # The lists with no customer: a customer's own is their rate contract (O876, the next test).
        (dealers,) = [row for row in self.read("/api/sales/price-lists/") if row["customer"] is None]
