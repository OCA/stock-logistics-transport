# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tools import mute_logger

from odoo.addons.shipment_advice_planner_toursolver.exceptions import ToursolverApiError

from .common import TestShipmentAdvicePlannerToursolverCommon


class TestToursolverAfterOptimization(TestShipmentAdvicePlannerToursolverCommon):
    def setUp(self):
        super().setUp()
        self.task = self._create_done_task()
        self.backend = self.task.toursolver_backend_id
        self.shipment = self.task.shipment_advice_ids
        self.tour = self.shipment.toursolver_tour_id

    def test_tour(self):
        self.assertEqual(len(self.shipment), 1)
        self.assertTrue(self.tour)
        self.assertEqual(self.tour.visit_ids.picking_ids, self.task.picking_ids)
        self.assertFalse(self.shipment.toursolver_sync_warning)

    def test_send_picking_new_stop(self):
        partner = self.env["res.partner"].create({"name": "New customer"})
        picking = self._create_picking(partner)
        picking.move_ids.shipment_advice_id = self.shipment
        self.assertEqual(self.shipment.toursolver_picking_to_send_ids, picking)
        self.assertIn(picking.name, self.shipment.toursolver_sync_warning)
        with self._patch_api("_api_add_visits", return_value={}) as add_visits:
            self.shipment.action_toursolver_send_pickings()
        add_visits.assert_called_once()
        target, orders = add_visits.call_args.args
        self.assertEqual(target, "SIMU1")
        self.assertEqual([o["id"] for o in orders], [f"{partner.id}_delivery"])
        self.assertIn(picking, self.task.picking_ids)
        self.assertEqual(self.shipment.toursolver_sent_picking_ids, picking)
        self.assertFalse(self.shipment.toursolver_picking_to_send_ids)
        self.assertIn("not yet planned", self.shipment.toursolver_sync_warning)

        # A simulation where the order is not yet planned is consistent
        current_order_ids = [v.stop_id for v in self.tour.visit_ids]
        result = self._fake_tours_result(self.task, order_ids=current_order_ids)
        result["unplannedOrders"] = [{"stopID": orders[0]["id"]}]
        self.task._apply_optimization_result(result)
        self.assertFalse(self.task.toursolver_error_message)
        self.assertEqual(self.shipment.toursolver_sent_picking_ids, picking)

        # The order is planned in the TourSolver UI and the simulation pushed
        order_ids = current_order_ids + [orders[0]["id"]]
        result = self._fake_tours_result(self.task, order_ids=order_ids)
        self.task._apply_optimization_result(result)
        self.assertEqual(self.task.state, "done")
        self.assertIn(picking, self.tour.visit_ids.picking_ids)
        self.assertFalse(self.shipment.toursolver_sent_picking_ids)
        self.assertEqual(picking.toursolver_visit_ids.tour_id, self.tour)
        self.assertEqual(picking.toursolver_visit_ids.sequence, len(order_ids))
        self.assertFalse(self.shipment.toursolver_sync_warning)

    def test_send_picking_existing_stop(self):
        visit = self.tour.visit_ids.filtered(lambda v: v.operation_type == "delivery")[
            :1
        ]
        picking = self._create_picking(visit.partner_id)
        picking.move_ids.shipment_advice_id = self.shipment
        self.assertEqual(self.shipment.toursolver_picking_to_send_ids, picking)
        with self._patch_api("_api_add_visits") as add_visits:
            self.shipment.action_toursolver_send_pickings()
        add_visits.assert_not_called()
        self.assertIn(picking, visit.picking_ids)
        self.assertEqual(picking.toursolver_visit_ids, visit)
        self.assertFalse(self.shipment.toursolver_sync_warning)

    def test_remove_picking_from_shared_stop(self):
        visit = self.tour.visit_ids.filtered(lambda v: len(v.picking_ids) > 1)[:1]
        if not visit:
            visit = self.tour.visit_ids[:1]
            extra = self._create_picking(visit.partner_id)
            extra.move_ids.shipment_advice_id = self.shipment
            self.shipment.action_toursolver_send_pickings()
        picking = visit.picking_ids[:1]
        self.shipment.planned_move_ids.filtered(
            lambda m: m.picking_id == picking
        ).shipment_advice_id = False
        self.assertEqual(self.shipment.toursolver_picking_removed_ids, picking)
        # the stop is still needed: nothing to do into TourSolver
        self.assertFalse(self.shipment.toursolver_sync_warning)
        # the next synchronization detaches the picking from the visit
        result = self._fake_tours_result(
            self.task, order_ids=[v.stop_id for v in self.tour.visit_ids]
        )
        self.task._apply_optimization_result(result)
        self.assertNotIn(picking, visit.picking_ids)
        self.assertFalse(self.shipment.toursolver_picking_removed_ids)
        self.assertFalse(self.task.toursolver_error_message)

    def test_remove_stop(self):
        visit = self.tour.visit_ids[:1]
        pickings = visit.picking_ids
        self.shipment.planned_move_ids.filtered(
            lambda m: m.picking_id in pickings
        ).shipment_advice_id = False
        warning = self.shipment.toursolver_sync_warning
        self.assertIn(visit.partner_id.display_name, warning)
        self.assertIn("optimize the shipment advice again", warning)
        # the stop is still into the simulation received: it's rejected
        self.task._apply_optimization_result(self._fake_tours_result(self.task))
        self.assertTrue(visit.exists())
        self.assertIn("not expected", self.task.toursolver_error_message)
        # the stop is removed into the TourSolver UI and the simulation pushed
        order_ids = [v.stop_id for v in self.tour.visit_ids - visit]
        result = self._fake_tours_result(self.task, order_ids=order_ids)
        self.task._apply_optimization_result(result)
        self.assertEqual(self.task.state, "done")
        self.assertFalse(visit.exists())
        self.assertFalse(self.shipment.toursolver_sync_warning)
        self.assertEqual(
            self.tour.visit_ids.mapped("sequence"),
            list(range(1, len(order_ids) + 1)),
        )

    def test_inconsistent_simulation_is_rejected(self):
        """A stop removed into TourSolver but still planned in Odoo"""
        visit = self.tour.visit_ids[:1]
        result_data = self.task.result_data
        sequences = self.tour.visit_ids.mapped("sequence")
        order_ids = [v.stop_id for v in self.tour.visit_ids - visit]
        result = self._fake_tours_result(self.task, order_ids=order_ids)
        self.task._apply_optimization_result(result)
        self.assertEqual(self.task.state, "done")
        self.assertIn("rejected", self.task.toursolver_error_message)
        self.assertIn(visit.partner_id.display_name, self.task.toursolver_error_message)
        # nothing changed
        self.assertTrue(visit.exists())
        self.assertEqual(self.tour.visit_ids.mapped("sequence"), sequences)
        self.assertEqual(self.task.result_data, result_data)
        self.assertIn("rejected", self.shipment.toursolver_sync_warning)
        # a consistent simulation is then accepted
        self.task._apply_optimization_result(self._fake_tours_result(self.task))
        self.assertFalse(self.task.toursolver_error_message)
        self.assertFalse(self.shipment.toursolver_sync_warning)

    def test_reoptimize(self):
        self.assertTrue(self.shipment.is_create_toursolver_task_allowed)
        self.shipment.create_toursolver_task()
        new_task = self.shipment.toursolver_task_id
        self.assertNotEqual(new_task, self.task)
        self.assertEqual(new_task.picking_ids, self.shipment.planned_picking_ids)
        self.assertFalse(self.shipment.is_create_toursolver_task_allowed)
        new_task.write({"task_id": "fake_task_2", "toursolver_status": "terminated"})
        with self._patch_api(
            "_api_status", return_value=self._status_result(simulation_ref="SIMU2")
        ):
            new_task._apply_optimization_result(self._fake_tours_result(new_task))
        self.assertEqual(new_task.state, "done")
        self.assertEqual(new_task.simulation_id.toursolver_id, "SIMU2")
        self.assertEqual(new_task.shipment_advice_ids, self.shipment)
        self.assertEqual(
            self.shipment.toursolver_tour_id.simulation_id, new_task.simulation_id
        )
        self.assertNotEqual(new_task.simulation_id, self.task.simulation_id)

    def test_export_operational_planning(self):
        with self._patch_api(
            "_api_export_to_operational_planning", return_value={"status": "OK"}
        ) as export:
            self.shipment.action_toursolver_export_operational_planning()
        request = export.call_args.args[0]
        self.assertEqual(request["taskId"], self.task.task_id)
        self.assertEqual(request["startDate"], self.task.date.strftime("%Y-%m-%d"))
        self.assertEqual(request["dayNums"], [1])
        self.assertEqual(
            request["resourceMapping"],
            [{"id": "D1", "operationalId": "d1@email.com", "day": 1}],
        )
        self.assertTrue(request["force"])
        self.assertTrue(self.shipment.toursolver_operational_planning_export_date)

    def test_zone_id(self):
        """The time zone of the tours doesn't depend on the user exporting them"""
        warehouse_partner = self.env["res.partner"].create({"name": "Warehouse"})
        self.task.warehouse_id.partner_id = warehouse_partner
        company_partner = self.task.warehouse_id.company_id.partner_id
        user = self.env.user
        user.tz = "America/New_York"
        warehouse_partner.tz = "Europe/Brussels"
        company_partner.tz = "Europe/Paris"
        self.assertEqual(self.task._get_zone_id(), "Europe/Brussels")
        warehouse_partner.tz = False
        self.assertEqual(self.task._get_zone_id(), "Europe/Paris")
        company_partner.tz = False
        self.assertEqual(self.task._get_zone_id(), "America/New_York")
        user.tz = False
        self.assertEqual(self.task.with_context(tz=False)._get_zone_id(), "UTC")

    def test_export_operational_planning_without_login(self):
        self.tour.toursolver_resource_id = False
        with self.assertRaisesRegex(UserError, "No mobile login"):
            self.task._export_to_operational_planning()

    def test_export_operational_planning_error(self):
        with self._patch_api(
            "_api_export_to_operational_planning",
            side_effect=ToursolverApiError("export failed"),
        ):
            with self.assertRaisesRegex(ToursolverApiError, "export failed"):
                self.shipment.action_toursolver_export_operational_planning()
        self.assertFalse(self.task.operational_planning_export_date)

    def test_fulfillment(self):
        visit = self.tour.visit_ids[:1]
        picking = visit.picking_ids[:1]
        with self._patch_api(
            "_api_fulfillment",
            return_value={
                "status": "OK",
                "operationalOrderAchievements": [
                    self._operational_order(visit),
                    {"status": "FINISHED", "simulationId": "unknown", "order": {}},
                ],
            },
        ) as fulfillment, patch.object(type(visit), "_on_fulfillment_updated") as hook:
            self.env["toursolver.backend"]._cron_sync_fulfillment()
        self.assertFalse(fulfillment.call_args.kwargs["last_update"])
        hook.assert_called_once()
        self.assertEqual(visit.fulfillment_status, "FINISHED")
        self.assertEqual(visit.fulfillment_operational_id, "d1@email.com")
        self.assertEqual(visit.achievement_comment, "Left at the reception")
        self.assertEqual(
            (visit.achievement_end - visit.achievement_start).total_seconds(), 300
        )
        self.assertEqual(picking.toursolver_visit_ids.fulfillment_status, "FINISHED")
        self.assertTrue(self.backend.fulfillment_last_update)
        # pickings are not modified
        self.assertNotEqual(picking.state, "done")

    def _update_fulfillment(self, operational_order):
        return self.env["toursolver.visit"]._update_fulfillment(
            self.backend, [operational_order]
        )

    def test_fulfillment_unknown_simulation(self):
        """The visit is found from the order id and the planned time"""
        visit = self.tour.visit_ids[:1]
        operational_order = self._operational_order(visit, simulationId="unknown")
        self.assertEqual(self._update_fulfillment(operational_order), visit)
        self.assertEqual(visit.fulfillment_status, "FINISHED")

    def test_fulfillment_unknown_simulation_other_day(self):
        visit = self.tour.visit_ids[:1]
        next_day = self._operational_order(visit)["start"] + 24 * 3600 * 1000
        operational_order = self._operational_order(
            visit, simulationId="unknown", start=next_day
        )
        self.assertFalse(self._update_fulfillment(operational_order))
        self.assertFalse(visit.fulfillment_status)

    def test_fulfillment_older_status_ignored(self):
        visit = self.tour.visit_ids[:1]
        visits = self.env["toursolver.visit"]
        started = dict(
            self._operational_order(visit, status="STARTED"),
            lastSynchroStatusChange=1765530000000,
        )
        finished = dict(
            self._operational_order(visit), lastSynchroStatusChange=1765530300000
        )
        visits._update_fulfillment(self.backend, [finished])
        updated = visits._update_fulfillment(self.backend, [started])
        self.assertFalse(updated)
        self.assertEqual(visit.fulfillment_status, "FINISHED")

    @mute_logger("TourSolver Connexion")
    def test_fulfillment_api_error(self):
        with self._patch_api(
            "_api_fulfillment", side_effect=ToursolverApiError("down")
        ):
            self.env["toursolver.backend"]._cron_sync_fulfillment()
        self.assertFalse(self.backend.fulfillment_last_update)

    def test_api_error_on_resync(self):
        """The shipment advices planned from the previous result remain valid"""
        with self._patch_api(
            "_api_tours_result", side_effect=ToursolverApiError("boom")
        ), self.assertRaisesRegex(ToursolverApiError, "boom"):
            self.task.button_resync_simulation()
        self.assertEqual(self.task.state, "done")

    def test_result_already_pushed(self):
        """The status and result of a task processed in the meantime (e.g. by
        a webhook) are not read again"""
        with self._patch_api("_api_status") as status, self._patch_api(
            "_api_tours_result"
        ) as tours_result:
            self.task.button_check_status()
            self.task.button_fetch_result()
        status.assert_not_called()
        tours_result.assert_not_called()
        self.assertEqual(self.task.state, "done")

    def test_sync_unprocessed_task(self):
        self.task.toursolver_status = "running"
        with self.assertRaises(UserError):
            self.task.button_resync_simulation()

    def test_api_fulfillment_params(self):
        with self._patch_api("_toursolver_call", return_value={}) as call:
            self.backend._api_fulfillment(
                start_date=self.shipment.create_date,
                last_update=self.shipment.create_date,
            )
        __, action = call.call_args.args
        params = call.call_args.kwargs["params"]
        self.assertEqual(action, "fulfillment")
        self.assertEqual(params["zoneId"], "UTC")
        self.assertRegex(params["startDate"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertIsNone(params["endDate"])

    def test_picking_visit_ids(self):
        self.assertEqual(
            self.task.picking_ids.toursolver_visit_ids, self.tour.visit_ids
        )

    def test_action_view_toursolver_visits(self):
        visit = self.tour.visit_ids[:1]
        picking = visit.picking_ids[:1]
        self.assertEqual(picking.toursolver_visit_count, 1)
        action = picking.action_view_toursolver_visits()
        self.assertEqual(action["res_model"], "toursolver.visit")
        self.assertEqual(action["res_id"], visit.id)
        # The picking is planned in the tour of another simulation
        simulation = self.tour.simulation_id.copy({"toursolver_id": "SIMU2"})
        other_tour = self.tour.copy({"simulation_id": simulation.id})
        other_visit = visit.copy(
            {"tour_id": other_tour.id, "picking_ids": [(6, 0, picking.ids)]}
        )
        self.assertEqual(picking.toursolver_visit_count, 2)
        action = picking.action_view_toursolver_visits()
        self.assertEqual(
            self.env["toursolver.visit"].search(action["domain"]), visit | other_visit
        )
        self.assertFalse(action.get("res_id"))
