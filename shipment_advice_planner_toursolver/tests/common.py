# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import copy
import json
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import requests

from odoo import Command
from odoo.tests.common import Form, TransactionCase

FIXTURES_DIR = Path(__file__).parent / "fixtures"

STOP_TYPE_VISIT = 0


def load_fixture(name):
    """Return a response of the TourSolver API stored in ``fixtures``.

    The fixtures are real responses of the API: see ``fixtures/README.md``.
    """
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text())


class TestShipmentAdvicePlannerToursolverCommon(TransactionCase):
    # The TourSolver API is patched by the tests: a call reaching the network
    # is a mistake of the test
    block_api_calls = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env.ref("stock.warehouse0")
        cls.pickings = cls.env["stock.picking"].search([])
        cls.context = {
            "active_ids": cls.pickings.filtered(
                lambda picking: picking.picking_type_code == "outgoing"
                and picking.picking_type_id.warehouse_id == cls.warehouse
            ).ids,
            "active_model": "stock.picking",
        }
        cls.resource_1 = cls.env.ref(
            "shipment_advice_planner_toursolver.toursolver_resource_r1_demo"
        )
        cls.resource_2 = cls.env.ref(
            "shipment_advice_planner_toursolver.toursolver_resource_r2_demo"
        )

    def setUp(self):
        super().setUp()
        if self.block_api_calls:
            patcher = patch.object(
                requests,
                "request",
                side_effect=AssertionError("Unpatched call to the TourSolver API"),
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        self.wizard_form = Form(
            self.env["shipment.advice.planner"].with_context(**self.context)
        )
        self.wizard_form.warehouse_id = self.warehouse

    def _create_task(self):
        self.wizard_form.shipment_planning_method = "toursolver"
        wizard = self.wizard_form.save()
        wizard.delivery_resource_ids = self.resource_1 | self.resource_2
        wizard.button_plan_shipments()
        return wizard.picking_to_plan_ids.toursolver_task_id

    # TourSolver API

    def _patch_api(self, method, **kwargs):
        """Patch a ``_api_*`` method of the TourSolver backend"""
        return patch.object(type(self.env["toursolver.backend"]), method, **kwargs)

    def _patch_status(self, simulation_ref="SIMU1"):
        """Patch the status, which gives the simulation of a terminated task"""
        return self._patch_api(
            "_api_status",
            return_value=self._status_result(simulation_ref=simulation_ref),
        )

    def _optimize_result(self, task_ref="TASK1"):
        return dict(load_fixture("optimize_result"), taskId=task_ref)

    def _status_result(self, optimize_status="TERMINATED", simulation_ref="SIMU1"):
        return dict(
            load_fixture("status_result"),
            optimizeStatus=optimize_status,
            simulationId=simulation_ref,
        )

    def _fake_tours_result(self, task, order_ids=None, resource=None):
        """Return an ``OptimToursResult`` with a single tour visiting orders.

        As the real one, it doesn't give the id of the simulation: only the
        status does.

        The tour of the ``tours_result`` fixture is used as model: its visits are
        replaced by a visit of each order, 3 minutes apart, in the given order.

        :param order_ids: the ids of the visited orders, those of the task by
            default
        :param resource: the resource of the tour, the resource 1 by default
        """
        if order_ids is None:
            order_ids = [order.id for order in task._get_orders()]
        resource_ref = (resource or self.resource_1).resource_id
        result = load_fixture("tours_result")
        tour = result["tours"][0]
        stops = tour["plannedOrders"]
        visit_model = next(s for s in stops if s["stopType"] == STOP_TYPE_VISIT)
        first_visit_index = stops.index(visit_model)
        before = stops[:first_visit_index]
        after = [
            s for s in stops[first_visit_index:] if s["stopType"] != STOP_TYPE_VISIT
        ]
        time_format = (
            "%H:%M:%S" if visit_model["stopStartTime"].count(":") == 2 else "%H:%M"
        )
        start_time = datetime.strptime(visit_model["stopStartTime"], time_format)
        visits = []
        for position, order_id in enumerate(order_ids, start=1):
            visit_time = start_time + timedelta(minutes=3 * (position - 1))
            visit = copy.deepcopy(visit_model)
            visit.update(
                {
                    "stopId": order_id,
                    "stopPosition": position,
                    "stopStartTime": visit_time.strftime(time_format),
                }
            )
            visits.append(visit)
        end_time = start_time + timedelta(minutes=3 * len(visits))
        for stop in after:
            stop["stopStartTime"] = end_time.strftime(time_format)
        tour["plannedOrders"] = before + visits + after
        tour["resourceId"] = resource_ref
        for stop in tour["plannedOrders"]:
            stop["resourceId"] = resource_ref
        result["taskId"] = task.task_id
        return result

    def _operational_order(self, visit, status="FINISHED", **values):
        """Return the ``OperationalOrder`` of the fulfillment of a visit"""
        operational_order = load_fixture("operational_order")
        operational_order["order"]["id"] = visit.stop_id
        operational_order["plannedOrder"]["stopId"] = visit.stop_id
        planned = visit.planned_datetime.replace(tzinfo=timezone.utc)
        operational_order.update(
            {
                "status": status,
                "simulationId": visit.simulation_id.toursolver_id,
                "start": int(planned.timestamp() * 1000),
            }
        )
        operational_order.update(values)
        return operational_order

    @contextmanager
    def _patch_optimization(self, result=None, simulation_ref="SIMU1"):
        """Patch the API to run an optimization.

        :param result: the ``OptimToursResult``, or a function returning it from
            the task. By default, a result visiting all the orders of the task
            with the resource 1.
        :return: the mocks of the API methods, by name
        """
        task_ref = "TASK1"

        def tours_result(task_id):
            task = self.env["toursolver.task"].search(
                [("task_id", "=", task_id)], order="id desc", limit=1
            )
            if callable(result):
                return result(task)
            if result is not None:
                return result
            return self._fake_tours_result(task)

        with ExitStack() as stack:
            yield {
                "optimize": stack.enter_context(
                    self._patch_api(
                        "_api_optimize", return_value=self._optimize_result(task_ref)
                    )
                ),
                "status": stack.enter_context(
                    self._patch_api(
                        "_api_status",
                        return_value=self._status_result(simulation_ref=simulation_ref),
                    )
                ),
                "tours_result": stack.enter_context(
                    self._patch_api("_api_tours_result", side_effect=tours_result)
                ),
            }

    def _run_optimization(self, task, result=None, simulation_ref="SIMU1"):
        """Send the request, check the status and fetch the result of a task"""
        with self._patch_optimization(
            result=result, simulation_ref=simulation_ref
        ) as mocks:
            task.button_send_request()
            task.button_check_status()
            task.button_fetch_result()
        return mocks

    def _create_done_task(self):
        """Return a completed optimization task planning a shipment advice."""
        task = self._create_task()
        self._run_optimization(task)
        self.assertEqual(task.state, "done", task.toursolver_error_message)
        return task

    def _create_picking(self, partner, picking_type=None):
        picking_type = picking_type or self.warehouse.out_type_id
        product = self.env.ref("product.product_product_9")
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": picking_type.id,
                "partner_id": partner.id,
                "location_id": picking_type.default_location_src_id.id,
                "location_dest_id": self.env.ref("stock.stock_location_customers").id,
                "move_ids": [
                    Command.create(
                        {
                            "name": product.name,
                            "product_id": product.id,
                            "product_uom": product.uom_id.id,
                            "product_uom_qty": 1,
                            "location_id": picking_type.default_location_src_id.id,
                            "location_dest_id": self.env.ref(
                                "stock.stock_location_customers"
                            ).id,
                        }
                    )
                ],
            }
        )
        picking.action_confirm()
        return picking
