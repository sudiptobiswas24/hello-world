

class ADesignIsApprovedByItsOwnBagsArtworkTests(CylinderTestCase):
    """
    Review of O822: a design was checked only for naming an artwork of its own customer's. D-ULT prints the laminated
    sack; Ultratech's 25 kg sack has its own artwork, v1 approved, while the laminated sack's v2 waits on them. Named
    on D-ULT, the 25 kg artwork read approved and the set ready on day 14, although the bag D-ULT prints was approved
    for nothing. Asked from both sides now: the design naming an artwork, and a specification naming the design.
    """

    def setUp(self):
        super().setUp()
        from apps.sales.artwork import ArtworkVersion

        self.small = Item.objects.create(sku="SACK-25", name="Ultratech 25 kg", uom=self.lam_bag.uom)
        self.small_art, _ = approved_artwork(self.customer, self.small, "Ultratech 25 kg")
        ArtworkVersion.objects.create(artwork=self.artwork, changes="BIS licence number changed").send(on_date=day(2))

    def test_a_design_cannot_name_the_artwork_of_a_bag_it_does_not_print(self):
        self.design.artwork = self.small_art
        with self.assertRaisesMessage(ValidationError, f"D-ULT names Ultratech 25 kg, the artwork of SACK-25, and "
                                                       f"{self.lam_spec.code} is {self.lam_bag.sku}: a design is "
                                                       "approved by the artwork of the bag it prints"):
            self.design.save()
        self.design.refresh_from_db()
        self.assertEqual((self.design.artwork, self.design.is_approved(), tooling_ready(self.lam_spec.bom, TODAY)),
                         (self.artwork, False, (None, "D-ULT's artwork is not approved")))

    def test_nor_a_specification_name_a_design_of_another_bags_artwork(self):
        # A design printing no bag yet may name any of its customer's artworks: which bag it prints is not known.
        small_design = PrintDesign.objects.create(code="D-ULT25", name="Ultratech 25 kg", customer=self.customer,
                                                  colours=4, artwork=self.small_art)
        spec = BagSpecification.objects.get(pk=self.lam_spec.pk)
        spec.ink_item = Item.objects.create(sku="INK", name="Ink", uom=self.kg)
        spec.print_design = small_design
        with self.assertRaisesMessage(ValidationError, f"D-ULT25 names Ultratech 25 kg, the artwork of SACK-25, and "
                                                       f"{spec.code} is {self.lam_bag.sku}"):
            spec.save()
        PrintDesign.objects.filter(pk=small_design.pk).update(artwork=None)
        spec.print_design.refresh_from_db()
        spec.save()
        self.assertEqual(spec.print_design.readiness(TODAY)[1],
                         "D-ULT25 names no artwork of the customer's in sales, so nothing says it is approved")
        # And back to the design of its own bag's artwork, which reads that artwork's v2 waiting.
        spec.print_design = self.design
        spec.save()

    def test_the_engineer_is_refused_beside_the_field(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        engineer = User.objects.create_user("engineer", password="x")
        engineer.groups.add(Group.objects.get(name="Process Engineer"))
        client = APIClient()
        client.force_authenticate(engineer)
        refused = client.patch(f"/api/manufacturing/print-designs/{self.design.pk}/", {"artwork": self.small_art.pk},
                               format="json")
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn("the artwork of SACK-25", " ".join(str(text) for text in refused.data["artwork"]))
        self.design.refresh_from_db()
        self.assertEqual(self.design.artwork, self.artwork)
