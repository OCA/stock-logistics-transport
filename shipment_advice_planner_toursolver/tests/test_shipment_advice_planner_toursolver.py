# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import json
from unittest.mock import patch

from freezegun import freeze_time

from odoo import Command, fields
from odoo.exceptions import UserError

from ..exceptions import ToursolverApiError, ToursolverTemporaryError
from ..models.tools import duration_to_hours
from .common import TestShipmentAdvicePlannerToursolverCommon


class TestShipmentAdvicePlannerToursolver(TestShipmentAdvicePlannerToursolverCommon):
    def test_wizard_plans_delivery_and_pickup_in_one_tour(self):
        delivery = self.pickings.filtered(
            lambda picking: (
                picking.picking_type_code == "outgoing"
                and picking.state == "assigned"
                and picking.picking_type_id.warehouse_id == self.warehouse
            )
        )[:1]
        self.assertTrue(delivery)
        picking_type = self.warehouse.in_type_id
        pickup = self.env["stock.picking"].create(
            {
                "picking_type_id": picking_type.id,
                "location_id": self.env.ref("stock.stock_location_customers").id,
                "location_dest_id": picking_type.default_location_dest_id.id,
                "partner_id": delivery.partner_id.id,
            }
        )
        product = delivery.move_ids[0].product_id
        self.env["stock.move"].create(
            {
                "name": product.name,
                "product_id": product.id,
                "product_uom": product.uom_id.id,
                "product_uom_qty": 1,
                "picking_id": pickup.id,
                "location_id": pickup.location_id.id,
                "location_dest_id": pickup.location_dest_id.id,
            }
        )
        pickup.action_confirm()
        pickup.action_assign()
        self.assertEqual(pickup.state, "assigned")
        pickings = delivery | pickup
        wizard = (
            self.env["shipment.advice.planner"]
            .with_context(active_model="stock.picking", active_ids=pickings.ids)
            .create(
                {
                    "warehouse_id": self.warehouse.id,
                    "shipment_planning_method": "toursolver",
                    "toursolver_force_delivery_first": True,
                    "delivery_resource_ids": [Command.set(self.resource_1.ids)],
                }
            )
        )
        self.assertEqual(wizard.picking_to_plan_ids, pickings)
        wizard.button_plan_shipments()
        task = pickings.toursolver_task_id
        self.assertEqual(len(task), 1)
        self.assertEqual(task.picking_ids, pickings)
        self.assertTrue(task.force_delivery_first)
        request = task._prepare_optimize_request()
        order_types = {order["id"]: order["type"] for order in request["orders"]}
        delivery_id = f"{delivery.partner_id.id}_delivery"
        pickup_id = f"{pickup.partner_id.id}_pickup"
        self.assertEqual(order_types, {delivery_id: 2, pickup_id: 1})
        resource_id = self.resource_1.resource_id
        result = {
            "status": "OK",
            "tours": [
                {
                    "resourceId": resource_id,
                    "plannedOrders": [
                        {"stopType": 1, "stopStartTime": "08:00", "dayId": "1"},
                        {
                            "resourceId": resource_id,
                            "stopId": delivery_id,
                            "stopType": 0,
                        },
                        {"resourceId": resource_id, "stopId": pickup_id, "stopType": 0},
                        {"stopType": 2, "stopStartTime": "09:00", "dayId": "1"},
                    ],
                    "deliveryCost": 0,
                    "additionalCost": 0,
                    "totalCost": 0,
                    "travelDistance": 0,
                    "travelDuration": "00:00",
                }
            ],
        }
        task.request_data = base64.b64encode(json.dumps(request).encode())
        task.toursolver_status = "terminated"
        with patch.object(
            type(task.toursolver_backend_id), "_api_tours_result", return_value=result
        ), self._patch_status():
            task.button_fetch_result()
        self.assertEqual(task.state, "done")
        shipment = task.shipment_advice_ids
        self.assertEqual(len(shipment), 1)
        self.assertEqual(shipment.shipment_type, "outgoing")
        self.assertEqual(shipment.planned_picking_ids, pickings)
        sequences = {
            order.operation_type: order.sequence
            for order in shipment.planned_partner_order_ids
        }
        self.assertEqual(sequences, {"delivery": 1, "pickup": 2})

    def test_toursolver_task_creation(self):
        self.wizard_form.shipment_planning_method = "toursolver"
        wizard = self.wizard_form.save()
        self.assertFalse(wizard.picking_to_plan_ids.toursolver_task_id)
        wizard.button_plan_shipments()
        task = wizard.picking_to_plan_ids.toursolver_task_id
        self.assertTrue(task)
        self.assertEqual(len(wizard.picking_to_plan_ids), 9)
        self.assertEqual(len(task.picking_ids), 9)

    def test_send_request_api_error(self):
        task = self._create_task()
        with self._patch_api(
            "_api_optimize", side_effect=ToursolverApiError("no orders found")
        ):
            task.button_send_request()
        self.assertEqual(task.state, "error")
        self.assertEqual(task.toursolver_error_message, "no orders found")
        self.assertTrue(task.request_data)

    def test_send_request_temporary_error(self):
        """The request is sent again by the next synchronization"""
        task = self._create_task()
        with self._patch_api(
            "_api_optimize", side_effect=ToursolverTemporaryError("Too many requests")
        ):
            task.button_send_request()
        self.assertEqual(task.state, "draft")
        self.assertFalse(task.task_id)
        self.assertEqual(task.toursolver_error_message, "Too many requests")
        self._send_request(task)
        self.assertEqual(task.state, "in_progress")
        self.assertFalse(task.toursolver_error_message)

    def test_orders_are_split_by_operation_type(self):
        task = self._create_task()
        deliveries = task.picking_ids.filtered(
            lambda picking: picking.picking_type_id.code == "outgoing"
        )[:2]
        pickup = self.env["stock.picking"].search(
            [
                ("picking_type_id.code", "=", "incoming"),
                ("partner_id", "!=", False),
            ],
            limit=1,
        )
        self.assertEqual(len(deliveries), 2)
        self.assertTrue(pickup)

        partner = self.env["res.partner"].create({"name": "Multi-operation customer"})
        deliveries.partner_id = partner
        pickup.partner_id = partner
        task.picking_ids = deliveries | pickup

        orders = task._prepare_request_orders()
        self.assertEqual(len(orders), 2)
        order_by_type = {order["type"]: order for order in orders}
        self.assertEqual(set(order_by_type), {0, 1})
        self.assertEqual(order_by_type[0]["id"], f"{partner.id}_delivery")
        self.assertEqual(order_by_type[1]["id"], f"{partner.id}_pickup")
        self.assertEqual(
            order_by_type[0]["customDataMap"]["pickingIds"],
            str(deliveries.ids),
        )
        self.assertEqual(
            order_by_type[1]["customDataMap"]["pickingIds"],
            f"[{pickup.id}]",
        )

    def _check_mixed_shipment_planning(self, same_partner, force_delivery_first):
        task = self._create_task()
        deliveries = task.picking_ids.filtered(
            lambda picking: picking.picking_type_id.code == "outgoing"
        )[:2]
        pickup = self.env["stock.picking"].search(
            [
                ("picking_type_id.code", "=", "incoming"),
                ("move_ids", "!=", False),
            ],
            limit=1,
        )
        self.assertEqual(len(deliveries), 2)
        self.assertTrue(pickup)

        delivery_partner = self.env["res.partner"].create({"name": "Delivery partner"})
        pickup_partner = (
            delivery_partner
            if same_partner
            else self.env["res.partner"].create({"name": "Pickup partner"})
        )
        deliveries.partner_id = delivery_partner
        pickup.partner_id = pickup_partner
        pickings = deliveries | pickup
        task.picking_ids = pickings
        task.force_delivery_first = force_delivery_first

        shipment = self.env["shipment.advice"].create(
            {
                "shipment_type": "outgoing",
                "warehouse_id": self.warehouse.id,
                "toursolver_task_id": task.id,
                "toursolver_resource_id": self.resource_1.id,
                "planned_move_ids": [Command.set(pickings.move_ids.ids)],
            }
        )
        request = task._prepare_optimize_request()
        orders = {order["id"]: order for order in request["orders"]}
        delivery_id = f"{delivery_partner.id}_delivery"
        pickup_id = f"{pickup_partner.id}_pickup"
        self.assertEqual(set(orders), {delivery_id, pickup_id})
        self.assertEqual(orders[delivery_id]["type"], 2 if force_delivery_first else 0)
        self.assertEqual(orders[pickup_id]["type"], 1)
        self.assertEqual(
            set(json.loads(orders[delivery_id]["customDataMap"]["pickingIds"])),
            set(deliveries.ids),
        )
        self.assertEqual(
            json.loads(orders[pickup_id]["customDataMap"]["pickingIds"]),
            pickup.ids,
        )
        task.write({"task_id": "fake_task_id", "toursolver_status": "terminated"})
        result = self._fake_tours_result(task)
        with patch.object(
            type(task.toursolver_backend_id), "_api_tours_result", return_value=result
        ), self._patch_status():
            task.button_fetch_result()
        self.assertEqual(task.state, "done")
        self.assertEqual(shipment.toursolver_tour_id, task.simulation_id.tour_ids)
        planned_orders = shipment.planned_partner_order_ids
        self.assertEqual(len(planned_orders), 2)
        for partner, operation_type, expected_pickings in (
            (delivery_partner, "delivery", deliveries),
            (pickup_partner, "pickup", pickup),
        ):
            planned = planned_orders.filtered(
                lambda order, p=partner, op=operation_type: (
                    order.partner_id == p and order.operation_type == op
                )
            )
            self.assertEqual(len(planned), 1)
            self.assertEqual(planned.stock_picking_ids, expected_pickings)

    def test_mixed_shipment_same_partner(self):
        self._check_mixed_shipment_planning(
            same_partner=True, force_delivery_first=False
        )

    def test_mixed_shipment_different_partners(self):
        self._check_mixed_shipment_planning(
            same_partner=False, force_delivery_first=False
        )

    def test_mixed_shipment_force_delivery_first(self):
        self._check_mixed_shipment_planning(
            same_partner=True, force_delivery_first=True
        )

    def test_mixed_shipment_different_partners_force_delivery_first(self):
        self._check_mixed_shipment_planning(
            same_partner=False, force_delivery_first=True
        )

    def test_force_delivery_first_is_copied_to_task(self):
        self.wizard_form.shipment_planning_method = "toursolver"
        self.wizard_form.toursolver_force_delivery_first = True
        wizard = self.wizard_form.save()
        wizard.button_plan_shipments()
        task = wizard.picking_to_plan_ids.toursolver_task_id
        self.assertTrue(task)
        self.assertTrue(task.force_delivery_first)

    def _send_request(self, task):
        with self._patch_api(
            "_api_optimize", return_value=self._optimize_result("TASK1")
        ) as optimize:
            task.button_send_request()
        self.assertEqual(task.state, "in_progress")
        self.assertFalse(task.toursolver_error_message)
        self.assertEqual(task.task_id, "TASK1")
        optimize.assert_called_once()
        return optimize.call_args.args[0]

    def test_send_request_without_resources(self):
        task = self._create_task()
        task.delivery_resource_ids = False
        request = self._send_request(task)
        self.assertEqual(request["resources"], [])
        self.assertEqual(
            {order["id"] for order in request["orders"]},
            {order.id for order in task._get_orders()},
        )

    def test_send_request_with_resources(self):
        task = self._create_task()
        request = self._send_request(task)
        self.assertEqual(
            [resource["id"] for resource in request["resources"]], ["D1", "D2"]
        )
        # the request is kept on the task
        self.assertEqual(json.loads(base64.b64decode(task.request_data)), request)

    def test_send_request_once(self):
        task = self._create_task()
        self._send_request(task)
        with self._patch_api("_api_optimize") as optimize:
            task.button_send_request()
        optimize.assert_not_called()

    @freeze_time("2023-02-15 10:30:00")
    def test_resource_properties(self):
        self.assertDictEqual(
            self.resource_1.with_context(
                tz="Europe/Brussels"
            )._get_resource_properties(),
            {
                "globalCapacity": 9999,
                "id": "D1",
                "loadBeforeDeparture": True,
                "mobileLogin": "d1@email.com",
                "noReload": True,
                "openStart": False,
                "useAllCapacities": False,
                "workPenalty": 0.0,
                "workStartTime": "11:30:00",
                "travelPenalty": 0.0,
                "fixedLoadingDuration": "00:00:00",
            },
        )

    def test_remaining_optimization_time(self):
        task = self._create_task()
        task.toursolver_backend_id.duration = 120
        self.assertEqual(task._get_remaining_optimization_time(), 0)
        with freeze_time("2026-12-18 10:00:00"):
            self._send_request(task)
        self.assertEqual(
            task.submission_date, fields.Datetime.to_datetime("2026-12-18 10:00:00")
        )
        # the optimization duration and a margin for the network latency
        self.assertEqual(task._get_optimization_time(), 125)
        with freeze_time("2026-12-18 10:01:30"):
            self.assertEqual(task._get_remaining_optimization_time(), 35)
        with freeze_time("2026-12-18 10:05:00"):
            self.assertEqual(task._get_remaining_optimization_time(), 0)

    def test_check_status(self):
        task = self._create_task()
        self._send_request(task)
        with self._patch_api(
            "_api_status", return_value=self._status_result("RUNNING")
        ) as status:
            task.button_check_status()
        status.assert_called_once_with("TASK1")
        self.assertEqual(task.state, "in_progress")
        self.assertEqual(task.simulation_id.toursolver_id, "SIMU1")
        with self._patch_api("_api_status", return_value=self._status_result()):
            task.button_check_status()
        self.assertEqual(task.state, "success")

    def test_check_status_error(self):
        task = self._create_task()
        self._send_request(task)
        status = dict(self._status_result("ERROR"), message="Optimization failed")
        with self._patch_api("_api_status", return_value=status):
            task.button_check_status()
        self.assertEqual(task.state, "error")
        self.assertEqual(task.toursolver_error_message, "Optimization failed")

    def test_check_status_temporary_error(self):
        """The optimization goes on: the status is checked again later"""
        task = self._create_task()
        self._send_request(task)
        with self._patch_api(
            "_api_status", side_effect=ToursolverTemporaryError("Too many requests")
        ):
            task.button_check_status()
        self.assertEqual(task.state, "in_progress")
        self.assertEqual(task.toursolver_error_message, "Too many requests")
        with self._patch_api("_api_status", return_value=self._status_result()):
            task.button_check_status()
        self.assertEqual(task.state, "success")
        self.assertFalse(task.toursolver_error_message)

    def test_fetch_result_temporary_error(self):
        task = self._create_task()
        self._send_request(task)
        with self._patch_api("_api_status", return_value=self._status_result()):
            task.button_check_status()
        with self._patch_api(
            "_api_tours_result", side_effect=ToursolverTemporaryError("Unavailable")
        ):
            task.button_fetch_result()
        self.assertEqual(task.state, "success")
        self.assertEqual(task.toursolver_error_message, "Unavailable")
        with self._patch_api(
            "_api_tours_result", return_value=self._fake_tours_result(task)
        ):
            task.button_fetch_result()
        self.assertEqual(task.state, "done", task.toursolver_error_message)
        self.assertFalse(task.toursolver_error_message)

    def test_get_result_ok(self):
        task = self._create_task()
        order_ids = [order.id for order in task._get_orders()]
        self.assertGreater(len(order_ids), 1)
        # TourSolver visits the orders in the reverse order with the resource 2
        order_ids.reverse()
        simulation_ref = "7FFFFE79906B42C27iTIDFHlQT2UHxnPr7yFzg"
        result = self._fake_tours_result(
            task, order_ids=order_ids, resource=self.resource_2
        )
        tour_data = result["tours"][0]
        stops = {stop["stopType"]: stop for stop in tour_data["plannedOrders"]}
        self._run_optimization(task, result=result, simulation_ref=simulation_ref)
        self.assertEqual(task.state, "done", task.toursolver_error_message)
        shipment = task.shipment_advice_ids
        self.assertEqual(shipment.toursolver_resource_id, self.resource_2)
        self.assertTrue(shipment.partner_sorting_enabled)
        self.assertEqual(shipment.planned_picking_ids, task.picking_ids)
        self.assertEqual(shipment.toursolver_nbr_tours, 1)
        self.assertEqual(shipment.toursolver_nbr_visits, len(order_ids))
        self.assertEqual(shipment.toursolver_delivery_cost, tour_data["deliveryCost"])
        self.assertEqual(
            shipment.toursolver_additional_cost, tour_data["additionalCost"]
        )
        self.assertEqual(shipment.toursolver_total_cost, tour_data["totalCost"])
        # the distance is expressed in meters
        self.assertEqual(
            shipment.toursolver_travel_distance, tour_data["travelDistance"] / 1000
        )
        self.assertEqual(
            shipment.toursolver_travel_duration,
            duration_to_hours(tour_data["travelDuration"]),
        )
        simulation = task.simulation_id
        self.assertEqual(simulation.toursolver_id, simulation_ref)
        self.assertEqual(simulation.begin_date, task.date)
        self.assertEqual(shipment.toursolver_simulation_id, simulation)
        # the tour starts and ends with the start (1) and end (2) stops
        start_dt = simulation._time_to_datetime(stops[1]["stopStartTime"], "1")
        end_dt = simulation._time_to_datetime(stops[2]["stopStartTime"], "1")
        self.assertEqual(shipment.toursolver_travel_start_dt, start_dt)
        self.assertEqual(shipment.toursolver_travel_end_dt, end_dt)
        self.assertAlmostEqual(
            shipment.toursolver_travel_total_time,
            (end_dt - start_dt).total_seconds() / 3600,
        )
        tour = shipment.toursolver_tour_id
        self.assertEqual(simulation.tour_ids, tour)
        self.assertEqual(tour.resource_ref, "D2")
        self.assertEqual(tour.toursolver_resource_id, self.resource_2)
        visits = tour.visit_ids.sorted("sequence")
        self.assertEqual(visits.mapped("sequence"), list(range(1, len(order_ids) + 1)))
        self.assertEqual(visits.mapped("stop_id"), order_ids)
        self.assertEqual(visits.picking_ids, shipment.planned_picking_ids)
        self.assertEqual(set(visits.mapped("operation_type")), {"delivery"})
        self.assertAlmostEqual(
            visits[0].stop_duration, duration_to_hours(stops[0]["stopDuration"])
        )
        picking = visits[0].picking_ids[:1]
        self.assertEqual(picking.toursolver_visit_ids, visits[0])
        planned_order = shipment.planned_partner_order_ids
        self.assertEqual(
            planned_order.filtered(lambda p: p.sequence == 1).partner_id,
            visits[0].partner_id,
        )

        # The simulation is modified into TourSolver: the order of the visits
        # is reversed. Synchronizing it again updates the existing records.
        order_ids.reverse()
        result = self._fake_tours_result(
            task, order_ids=order_ids, resource=self.resource_2
        )
        with self._patch_api("_api_tours_result", return_value=result) as tours_result:
            # The result has already been processed
            task.button_fetch_result()
            tours_result.assert_not_called()
            task.button_resync_simulation()
        self.assertEqual(task.simulation_id, simulation)
        self.assertEqual(simulation.tour_ids, tour)
        self.assertEqual(tour.visit_ids, visits)
        self.assertEqual(tour.visit_ids.sorted("sequence").mapped("stop_id"), order_ids)
        self.assertEqual(task.shipment_advice_ids, shipment)
        self.assertEqual(
            planned_order.filtered(lambda p: p.sequence == 1).partner_id,
            tour.visit_ids.sorted("sequence")[0].partner_id,
        )

    def test_get_result_ko(self):
        task = self._create_task()
        orders = task._get_orders()
        missing_order = orders[0]
        result = self._fake_tours_result(
            task, order_ids=[order.id for order in orders[1:]]
        )
        self._run_optimization(task, result=result)
        self.assertEqual(task.toursolver_status, "error")
        self.assertEqual(task.state, "error")
        self.assertEqual(
            task.toursolver_error_message,
            "The following operations are not found into the optimization result: "
            f"{missing_order.partner.display_name} (delivery)",
        )
        self.assertTrue(task.result_data)
        self.assertFalse(task.shipment_advice_ids)
        self.assertFalse(task.simulation_id.tour_ids)

    def test_pushed_result_is_processed(self):
        """A result pushed through a webhook is processed even if the status of
        the task has not been polled yet."""
        task = self._create_task()
        task.write({"task_id": "fake_task_id", "toursolver_status": "running"})
        self.assertEqual(task.state, "in_progress")
        # the simulation is only given by the status
        with self._patch_status() as status:
            task._apply_optimization_result(self._fake_tours_result(task))
        status.assert_called_once_with("fake_task_id")
        self.assertEqual(task.state, "done")
        self.assertEqual(task.simulation_id.toursolver_id, "SIMU1")
        self.assertTrue(task.simulation_id.tour_ids)
        self.assertEqual(
            task.shipment_advice_ids.toursolver_tour_id, task.simulation_id.tour_ids
        )

    def test_result_is_polled(self):
        task = self._create_task()
        self.assertFalse(task._is_result_pushed())
        self.assertNotIn("sendResultToWebhook", task._prepare_request_options())

    def test_cron_sync_task(self):
        task = self._create_task()
        with self._patch_optimization():
            self.env[task._name]._cron_sync_task()
            self.assertEqual(task.state, "in_progress")
            self.env[task._name]._cron_sync_task()
        self.assertEqual(task.state, "done")
        self.assertEqual(
            task.shipment_advice_ids.toursolver_resource_id, self.resource_1
        )

    def test_backend_definition_creation(self):
        backend = self.env["toursolver.backend"].create({"name": "backend"})
        self.assertTrue(backend.definition_id)

    def test_recreate_task(self):
        """
        Recreate toursolver task

        It may happen that the shipment advice is created after the toursolver task is
        completed, and the user decides to add a picking to it.
        It's easier to have an action on the shipment advice to recreate the toursolver
        task without going through the planner again.

        As a safeguard, we do not allow this action while an optimization is in
        progress. When the task is recreated, the new task will not generate a new
        shipment advice but will be assigned to the existing one.
        """
        task = self._create_done_task()
        shipment = task.shipment_advice_ids
        self.assertEqual(shipment.state, "confirmed")
        self.assertTrue(shipment.is_create_toursolver_task_allowed)
        task.unlink()
        self.assertTrue(shipment.is_create_toursolver_task_allowed)
        shipment.partner_sorting_enabled = False
        self.assertFalse(shipment.planned_partner_order_ids)
        shipment.create_toursolver_task()
        self.assertTrue(shipment.partner_sorting_enabled)
        self.assertTrue(shipment.planned_partner_order_ids)
        self.assertTrue(shipment.toursolver_task_id)
        task = shipment.toursolver_task_id
        self.assertEqual(task.state, "draft")
        self.assertFalse(shipment.is_create_toursolver_task_allowed)
        with self.assertRaises(UserError):
            shipment.create_toursolver_task()
        with self._patch_optimization():
            task.button_send_request()
            self.assertEqual(task.state, "in_progress")
            task.button_check_status()
            self.assertEqual(task.state, "success")
            shipment.partner_sorting_enabled = False
            task.button_fetch_result()
        self.assertEqual(task.state, "done")
        self.assertEqual(task.shipment_advice_ids, shipment)
        self.assertEqual(shipment.state, "confirmed")
        self.assertTrue(shipment.partner_sorting_enabled)
        self.assertEqual(
            sorted(shipment.planned_partner_order_ids.mapped("sequence")),
            list(range(1, len(task._get_orders()) + 1)),
        )
