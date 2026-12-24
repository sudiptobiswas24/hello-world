"""
O535: the GSTR-1 JSON against the offline tool's shape (gstr1_schema.py), a test per table, on the September
month of tests.py (every table touched), and the shape's own refusals of what the tool refuses.
"""

import json
from decimal import Decimal

from django.test import SimpleTestCase

from .gstr1_schema import problems
from .returns import _gstn_advances, gstr1, gstr1_json, gstr1_json_text
from .tests import SEPTEMBER, GstReturnTestCase, SeptemberReturnTests


def within(found, table):
    return [problem for problem in found if problem.startswith(f"gstr1.{table}") or problem.startswith(f"{table}[")]


class EachTableHasTheToolsShapeTests(GstReturnTestCase):
    september_trade = SeptemberReturnTests.september_trade

    def setUp(self):
        super().setUp()
        self.september_trade()

    def payload(self):
        return gstr1_json(gstr1(*SEPTEMBER))

    def check(self, table, present=True):
        payload = self.payload()
        if present:
            self.assertTrue(payload.get(table), f"September carries no {table}")
        self.assertEqual(within(problems(payload), table), [])
        return payload[table]

    def test_the_whole_file(self):
        payload = self.payload()
        self.assertEqual(problems(payload), [])
        # Written as the file is, and read back: the numbers stay numbers, at their places.
        read = json.loads(gstr1_json_text(payload), parse_float=Decimal)
        self.assertEqual(problems(read), [])

    def test_header(self):
        payload = self.payload()
        self.assertEqual((payload["fp"], payload["gstin"]), ("092026", self.settings.gstin))
        self.assertEqual([p for p in problems(payload) if p.count(".") == 1 and "[" not in p], [])

    def test_b2b(self):
        (first, *_) = self.check("b2b")
        self.assertEqual(sorted(first["inv"][0]), ["idt", "inum", "inv_typ", "itms", "pos", "rchrg", "val"])
        self.assertEqual(sorted(first["inv"][0]["itms"][0]), ["itm_det", "num"])

    def test_b2cl(self):
        self.check("b2cl")

    def test_exp_items_are_flat_not_numbered(self):
        (rows,) = self.check("exp")
        self.assertEqual(sorted(rows["inv"][0]["itms"][0]), ["csamt", "iamt", "rt", "txval"])

    def test_b2cs_carries_only_its_own_heads(self):
        for row in self.check("b2cs"):
            heads = {key for key in row if key in ("iamt", "camt", "samt")}
            self.assertEqual(heads, {"iamt"} if row["sply_ty"] == "INTER" else {"camt", "samt"})

    def test_cdnr(self):
        self.check("cdnr")

    def test_cdnur(self):
        self.check("cdnur")

    def test_nil(self):
        self.check("nil")

    def test_hsn_is_split_into_hsn_b2b_and_hsn_b2c(self):
        hsn = self.check("hsn")
        self.assertEqual(set(hsn), {"hsn_b2b", "hsn_b2c"})
        self.assertEqual(len(hsn["hsn_b2b"]), 3)

    def test_doc_issue(self):
        self.check("doc_issue")


class AdvancesHaveTheToolsShapeTests(SimpleTestCase):
    def test_at_and_txpd(self):
        rows = [{"place_of_supply": "27", "supply": "intra", "rate": Decimal("18.0000"), "taxable": Decimal("2000.00"),
                 "igst": Decimal("0"), "cgst": Decimal("180.00"), "sgst": Decimal("180.00"), "cess": Decimal("0")}]
        payload = {"gstin": "27AABCU9603R1ZM", "fp": "092026", "at": _gstn_advances(rows),
                   "txpd": _gstn_advances(rows)}
        self.assertEqual(problems(payload), [])


class TheShapeRefusesWhatTheToolRefusesTests(SimpleTestCase):
    """Each shape O535 named, planted, is caught."""

    base = {"gstin": "27AABCU9603R1ZM", "fp": "092026"}

    def test_hsn_as_b2b_and_b2c(self):
        found = problems({**self.base, "hsn": {"b2b": [], "b2c": []}})
        self.assertIn("gstr1.hsn.b2b: not a key the tool knows", found)

    def test_export_items_numbered(self):
        invoice = {"inum": "INV-1", "idt": "10-09-2026", "val": Decimal("8300.00"),
                   "itms": [{"num": 1, "itm_det": {"rt": 0, "txval": Decimal("8300.00"), "iamt": Decimal("0")}}]}
        found = problems({**self.base, "exp": [{"exp_typ": "WOPAY", "inv": [invoice]}]})
        self.assertIn("gstr1.exp[0].inv[0].itms[0].num: not a key the tool knows", found)

    def test_a_float_a_text_number_and_a_third_decimal_place(self):
        row = {"sply_ty": "INTRA", "pos": "27", "typ": "OE", "rt": Decimal("18"), "txval": 500.0,
               "camt": "45.00", "samt": Decimal("45.005"), "csamt": Decimal("0")}
        found = problems({**self.base, "b2cs": [row]})
        self.assertEqual(len([p for p in found if p.startswith("gstr1.b2cs[0].")]), 3, found)

    def test_a_date_a_state_and_a_rate_the_tool_does_not_know(self):
        invoice = {"inum": "INV-1", "idt": "2026-09-10", "val": Decimal("1180.00"), "pos": "99", "rchrg": "N",
                   "inv_typ": "R", "itms": [{"num": 1, "itm_det": {"rt": Decimal("17"), "txval": Decimal("1000.00")}}]}
        found = problems({**self.base, "b2b": [{"ctin": "27AABCU9603R1ZM", "inv": [invoice]}]})
        self.assertEqual(sorted(p.split(":")[0] for p in found),
                         ["gstr1.b2b[0].inv[0].idt", "gstr1.b2b[0].inv[0].itms[0].itm_det.rt",
                          "gstr1.b2b[0].inv[0].pos"])

    def test_a_missing_key_and_a_cdnur_place_off_b2cl(self):
        note = {"typ": "EXPWOP", "ntty": "C", "nt_num": "CN-1", "nt_dt": "10-09-2026", "val": Decimal("100.00"),
                "pos": "96", "itms": [{"num": 1, "itm_det": {"rt": 0, "txval": Decimal("100.00")}}]}
        found = problems({"fp": "092026", "cdnur": [note]})
        self.assertIn("gstr1.gstin: missing", found)
        self.assertIn("cdnur[0]: pos is given for B2CL notes and only for them", found)


class TheFileIsHandedOutOnlyInTheToolsShapeTests(GstReturnTestCase):
    september_trade = SeptemberReturnTests.september_trade

    def setUp(self):
        super().setUp()
        self.september_trade()

    def test_as_the_gst_officer(self):
        from unittest import mock

        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("officer", password="x")
        user.groups.add(Group.objects.get(name="GST Officer"))
        client = APIClient()
        client.force_authenticate(user)
        got = client.get("/api/gst/gstr1/json/", {"period": "2026-09"})
        self.assertEqual(got.status_code, 200, got.content)
        self.assertEqual(problems(json.loads(got.content, parse_float=Decimal)), [])
        with mock.patch("apps.gst.gstr1_schema.problems", return_value=["gstr1.b2b[0].inv[0].pos: a state code"]):
            refused = client.get("/api/gst/gstr1/json/", {"period": "2026-09"})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("a state code", str(refused.json()))
