from django.apps import AppConfig


class ManufacturingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.manufacturing"
    label = "manufacturing"

    def ready(self):
        from apps.accounting.models import register_dated_draft

        from .jobwork import JobWorkChallan
        from .orders import MaterialIssue, ProductionEntry, TimeBooking
        from .outside import OutsideMovement
        from .rebatch import Rebatch

        # A period closes with no draft that would post (or, a challan, be returned) into it (O361).
        register_dated_draft(MaterialIssue, "issue_date", lambda issue: (
            "material return" if issue.direction != "issue" else "material issue"))
        register_dated_draft(ProductionEntry, "entry_date", lambda entry: "production entry")
        register_dated_draft(TimeBooking, "booking_date", lambda booking: "time booking")
        register_dated_draft(OutsideMovement, "movement_date", lambda movement: "outside movement")
        register_dated_draft(JobWorkChallan, "challan_date", lambda challan: "job-work challan")
        register_dated_draft(Rebatch, "rebatched_on", lambda rebatch: "rebatch")

        # A truck leaves with the bales its weighbridge net says it carries (g103).
        from apps.inventory.gate import register_departure_check

        from .bales import weight_against_the_load

        register_departure_check(weight_against_the_load)

        from apps.inventory.scanning import ScanDocument, register_scan_document

        from .scanning import issue_scan_actions

        def _issues():
            from .views import MaterialIssueViewSet
            return MaterialIssueViewSet

        register_scan_document(ScanDocument("material_issue", "material issue", _issues, issue_scan_actions,
                                            open={"posted": False, "direction": "issue"},
                                            describe=lambda issue: f"for {issue.work_order.number or issue.work_order}"))
        from apps.hr.attendance import register_shift_clock
        from apps.hr.payroll import register_piece_measure
        from apps.inventory.models import register_unit_provider
        from apps.inventory.costing import register_pooled_move
        from apps.inventory.tracking import register_lot_commitment
        from apps.quality.release import register_lot_decided, register_lot_sources
        from apps.sales.models import register_material_checker, register_ownership_checker

        from .compliance import material_problems
        from .conversion import bags_converted, floor_checks_decided, liners_sealed
        from .inward import ownership_problems
        from .piecework import kilograms_woven, metres_woven
        from .rebatch import made_into, pooled_into, sources
        from .shifts import shift_starts
        from .tape_loads import creel_promises
        from .trace import held_inputs, made_into_by_runs
        from .woven import sack_units

        register_unit_provider(sack_units)
        # What a rebatch took went into the batches it made: followed there (seen #9).
        register_pooled_move(pooled_into)
        # Tape on a backflushed run's creels is on the shelf and not free (O133).
        register_lot_commitment(creel_promises)
        # A sealed bale's bags go only as the bale (O691): held against every other draw, still cover for a plan.
        from apps.inventory.tracking import register_lot_seal

        from .bales import bale_seals

        register_lot_seal(bale_seals)
        register_lot_sources(sources, made_into)
        # Production is a lineage too: a recall follows the runs, as the trace does (O207).
        register_lot_sources(held_inputs, made_into_by_runs)
        # A bundle decided closes the to-dos on the off roll and coating it came from (review F8).
        register_lot_decided(floor_checks_decided)
        # The ISI register counts a lot's bags by what production put into it, net of voids (review of L29).
        from apps.quality.bis import register_lot_output

        from .orders import output_into

        register_lot_output(output_into)
        register_material_checker(material_problems)
        register_ownership_checker(ownership_problems)
        register_piece_measure("metres_woven", "Metres woven", metres_woven)
        register_piece_measure("kilograms_woven", "Kilograms woven", kilograms_woven)
        register_piece_measure("bags_converted", "Bags cut and stitched", bags_converted)
        register_piece_measure("liners_sealed", "Liners cut and sealed", liners_sealed)
        register_shift_clock(shift_starts)
