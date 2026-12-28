
    def test_each_shared_view_is_offered_to_someone_beside_its_keeper(self):
        """O877: both shared views were shared with roles only their makers held, so nobody could pick them up."""
        def offered(username, screen):
            return [(row["name"], row["kept_by"], row["mine"]) for row in
                    self.as_(username).get("/api/core/saved-filters/", {"screen": screen}).json()]

        self.assertEqual(offered("priya", "/sales/invoices"), [("Posted invoices", "Imran Shaikh", False)])
        self.assertEqual(offered("ravi", "/purchasing/bills"), [("Bills to post", "Plant Administrator", False)])
        # Shared with a role, not with everyone: the AR Manager and the accountant are offered neither.
        self.assertEqual(offered("rohit", "/sales/invoices"), [("Drafts to post", "Rohit Bhosale", True)])
        self.assertEqual(offered("anita", "/purchasing/bills"), [])
