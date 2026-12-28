
    def test_sahyadris_rate_contract_prices_imrans_draft_order(self):
        """O876: the demo showed no rate contract. Figures in /home/user/work/calc_w3-portal/part3_demo.py."""
        from django.utils import timezone

        from apps.core.models import Party

        sahyadri = Party.objects.get(code="C-SAHY")
        (contract,) = [row for row in self.read("/api/sales/price-lists/") if row["customer"] is not None]
        today = timezone.localdate()
        start = datetime.date(today.year if today.month >= 4 else today.year - 1, 4, 1)
        self.assertEqual((contract["code"], contract["customer"], contract["customer_name"], contract["is_default"],
                          contract["valid_from"], contract["valid_to"]),
                         ("RC-SAHY", sahyadri.pk, "Sahyadri Cement Works", False, start.isoformat(),
                          datetime.date(start.year + 1, 3, 31).isoformat()))
        self.assertEqual([(entry["item_label"].split(" ")[0], entry["min_quantity"], entry["unit_price"])
                          for entry in contract["entries"]], [("SACK-CEM50", "1.0000", "9.70")])
        # Imran, the rep who carries Sahyadri, reads his draft priced on it.
        drafts = self.read(f"/api/sales/sales-orders/?customer={sahyadri.pk}&status=draft", "imran")
        (order,) = [row for row in drafts if any(line["rate_contract_code"] == "RC-SAHY" for line in row["lines"])]
        (line,) = order["lines"]
        self.assertEqual((line["quantity"], line["unit_price"], line["contract_price"], line["rate_contract_code"]),
                         ("20000.0000", "9.70", "9.70", "RC-SAHY"))
        self.assertEqual((order["subtotal"], order["tax_total"], order["total"]), ("194000.00", "34920.00", "228920.00"))
