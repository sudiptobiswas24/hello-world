
    def test_part_b_prints_the_figures_the_year_statement_gives(self):
        """The paper says what the statement says: the layout is handed the year's figures, not worked again."""
        from unittest import mock

        from apps.core.documents import grouped
        from apps.hr import salary_tax_print

        with mock.patch.object(salary_tax_print, "render_document", return_value=b"%PDF") as drawn:
            salary_tax_print.tax_year_pdf(self.b, datetime.date(2026, 4, 1))
        laid_out = drawn.call_args.kwargs
        # Worked in calc_g134/o718_partb.py: two months of 1,10,000; less 75,000; nothing taxed under 4 lakh;
        # 3,900 deducted each month.
        self.assertEqual([amount for _, amount in laid_out["table"][1]],
                         [grouped(Decimal(x)) for x in ("220000.00", "0.00", "75000.00", "0.00", "145000.00", "0.00")])
        self.assertEqual([amount for _, amount in laid_out["totals"]], [Decimal("0.00"), Decimal("7800.00")])
        self.assertEqual(laid_out["number"], "2026-27-B")
        self.assertIn("Form 130", laid_out["heading"])
