"""The company's logo: uploaded once, refused in words when it is not a picture we print, and drawn at the head of
every page render_document prints; taken off, the pages print without it; a kept letterhead reprints its own."""

from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from . import company_logo
from .company_logo import CompanyLogo, fitted, read_picture
from .documents import issuer, printed_letterhead, render_document
from .history import RecordEvent
from .models import Company, Currency, Party


def picture(width=300, height=120, kind="PNG"):
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buffer, format=kind)
    return buffer.getvalue()


def images_on(pdf):
    """How many pictures the PDF draws: each is an /Image XObject."""
    return pdf.count(b"/Subtype /Image")


class TheBoxTests(SimpleTestCase):
    def test_a_logo_keeps_its_shape_inside_forty_by_eighteen_millimetres(self):
        # Worked in calc_w2-plat/part2/scenarios.py, L10 and L11.
        self.assertEqual(tuple(round(side, 1) for side in fitted(300, 120)), (40.0, 16.0))
        self.assertEqual(tuple(round(side, 1) for side in fitted(100, 100)), (18.0, 18.0))

    def test_what_is_not_a_picture_we_print_is_refused_in_words(self):
        cases = [
            (b"", "Choose a picture: a PNG or JPEG file."),
            (b"%PDF-1.4 not a picture", "This is not a PNG or JPEG picture."),
            (picture(kind="GIF"), "A GIF picture is not printed; a PNG or JPEG is."),
            (picture(4001, 10), "The picture is 4001x10 pixels, larger than 4,000 a side."),
            (b"\x89PNG" + b"0" * (1024 * 1024), "The picture is 1,048,580 bytes, larger than 1 MB; make it smaller."),
        ]
        for data, words in cases:
            with self.subTest(words=words), self.assertRaises(ValidationError) as refused:
                read_picture(data)
            self.assertEqual(refused.exception.message_dict, {"logo": [words]})

    def test_a_png_and_a_jpeg_are_read_for_what_they_are(self):
        self.assertEqual(read_picture(picture()), ("image/png", 300, 120))
        self.assertEqual(read_picture(picture(64, 32, "JPEG")), ("image/jpeg", 64, 32))


class LogoTestCase(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)
        self.inr = Currency.objects.create(code="INR", name="Rupee", symbol="₹", is_base=True)
        self.company = Company.objects.create(name="Deccan Polysacks", base_currency=self.inr, tax_id="27AAAAA0000A1Z5")
        self.customer = Party.objects.create(code="C-1", name="Shree Cement")

    def login(self, role):
        user = User.objects.create_user(role.lower().replace(" ", "_"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return user, client

    def page(self, **kwargs):
        return render_document(heading="Note", document=None, party=self.customer, address=None,
                               meta=[["Number", "N-1"]], totals=[["Total", Decimal("10.00")]], currency=self.inr,
                               table=(["What", "Amount"], [["A line", "10.00"]], [120, 54]), **kwargs)


class TheLogoOnEveryPageTests(LogoTestCase):
    def test_uploaded_it_heads_every_page_and_taken_off_it_does_not(self):
        self.assertEqual(images_on(self.page()), 0)
        logo = company_logo.upload(self.company, picture(), name="mark.png")
        self.assertEqual(images_on(self.page()), 1)
        company_logo.take_off(self.company)
        self.assertEqual(images_on(self.page()), 0)
        # The logo itself stays on file, for whatever printed it.
        self.assertTrue(CompanyLogo.objects.filter(pk=logo.pk).exists())
        with self.assertRaisesMessage(ValidationError, "The company has no logo to take off."):
            company_logo.take_off(self.company)

    def test_a_kept_letterhead_reprints_the_logo_it_was_issued_with(self):
        first = company_logo.upload(self.company, picture(), name="old.png")
        kept = issuer(Company.get())
        self.assertEqual(kept["logo"], first.pk)
        company_logo.take_off(self.company)
        # Issued with a logo: reprinted with it, though the company prints none now.
        self.assertEqual(images_on(self.page(letterhead_text=printed_letterhead(kept))), 1)
        # Kept before logos were printed: reprinted without one, as it was issued.
        older = {key: value for key, value in kept.items() if key != "logo"}
        company_logo.upload(self.company, picture(80, 40), name="new.png")
        self.assertEqual(images_on(self.page(letterhead_text=printed_letterhead(older))), 0)

    def test_a_logo_is_kept_as_uploaded(self):
        logo = company_logo.upload(self.company, picture(), name="mark.png")
        logo.name = "renamed.png"
        with self.assertRaises(Exception):
            logo.save()
        with self.assertRaises(Exception):
            logo.delete()


class TheLogoThroughTheApiTests(LogoTestCase):
    def test_whoever_keeps_the_company_uploads_it_and_takes_it_off(self):
        user, client = self.login("Controller")
        url = f"/api/core/company/{self.company.pk}/logo/"
        made = client.post(url, {"logo": SimpleUploadedFile("mark.png", picture(), content_type="image/png")},
                           format="multipart")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual({key: made.data["logo"][key] for key in ("name", "kind", "width", "height", "uploaded_by")},
                         {"name": "mark.png", "kind": "image/png", "width": 300, "height": 120,
                          "uploaded_by": "controller"})
        shown = client.get(url)
        self.assertEqual((shown.status_code, shown["Content-Type"]), (200, "image/png"))
        self.assertEqual(shown.content, picture())
        sample = client.get(f"/api/core/company/{self.company.pk}/letterhead-sample/")
        self.assertEqual((sample.status_code, images_on(sample.content)), (200, 1))
        # One line in the company's history for each, through the API.
        self.assertEqual(
            list(RecordEvent.objects.filter(object_id=self.company.pk, changes__has_key="logo")
                 .values_list("through", flat=True)), ["api"])
        gone = client.delete(url)
        self.assertEqual((gone.status_code, gone.data["logo"]), (200, None))
        self.assertEqual(client.get(url).status_code, 404)

    def test_a_file_that_is_not_a_picture_is_refused_beside_the_box(self):
        _user, client = self.login("Controller")
        refused = client.post(f"/api/core/company/{self.company.pk}/logo/",
                              {"logo": SimpleUploadedFile("mark.png", b"not a picture", content_type="image/png")},
                              format="multipart")
        self.assertEqual((refused.status_code, refused.data), (400, {"logo": ["This is not a PNG or JPEG picture."]}))
        self.assertIsNone(Company.get().logo_id)

    def test_whoever_only_reads_the_company_sees_the_logo_and_cannot_change_it(self):
        company_logo.upload(self.company, picture(), name="mark.png")
        _user, client = self.login("Auditor")
        url = f"/api/core/company/{self.company.pk}/logo/"
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.post(url, {"logo": SimpleUploadedFile("x.png", picture(), content_type="image/png")},
                                     format="multipart").status_code, 403)
        self.assertEqual(client.delete(url).status_code, 403)
        self.assertIsNotNone(Company.get().logo_id)

    def test_the_logo_is_not_set_by_a_patch(self):
        _user, client = self.login("Controller")
        logo = company_logo.upload(self.company, picture(), name="mark.png")
        company_logo.take_off(self.company)
        client.patch(f"/api/core/company/{self.company.pk}/", {"logo": logo.pk}, format="json")
        self.assertIsNone(Company.get().logo_id)


class EveryPdfThroughTheSharedHeadTests(SimpleTestCase):
    def test_a_pdf_built_anywhere_else_is_reported_and_none_is(self):
        from pathlib import Path

        from .management.commands.audit_invariants import Command, app_sources

        audit = Command()
        found = audit.pdfs_outside_the_shared_head({"stores": {Path("apps/stores/papers.py"):
                                                               "page = SimpleDocTemplate(buffer)\n"}})
        self.assertEqual([shape for shape, _detail in found], ["pdf built outside the letterhead"])
        self.assertEqual(audit.pdfs_outside_the_shared_head(app_sources()), [])
