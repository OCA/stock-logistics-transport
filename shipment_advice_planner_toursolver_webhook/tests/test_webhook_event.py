# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.tools import mute_logger

from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.queue_job.tests.common import trap_jobs
from odoo.addons.shipment_advice_planner_toursolver.exceptions import (
    ToursolverApiError,
    ToursolverTemporaryError,
)
from odoo.addons.shipment_advice_planner_toursolver.tests.common import (
    TestShipmentAdvicePlannerToursolverCommon,
)

BACKEND_LOGGER = (
    "odoo.addons.shipment_advice_planner_toursolver_webhook.models.toursolver_backend"
)

PROCESS_BY_TYPE = {
    "OPTIMIZATION_RESULT_AUTO": "auto",
    "OPTIMIZATION_RESULT_MANUAL": "manual",
    "FULFILLMENT": "fulfillment",
}


class TestToursolverWebhookEvent(TestShipmentAdvicePlannerToursolverCommon):
    def setUp(self):
        super().setUp()
        self.task = self._create_done_task()
        self.backend = self.task.toursolver_backend_id
        self.backend.write(
            {
                "webhook_auto_export": True,
                "webhook_manual_export": True,
                "webhook_fulfillment": True,
            }
        )
        self.tour = self.task.shipment_advice_ids.toursolver_tour_id
        self.event_model = self.env["toursolver.webhook.event"]

    def _receive(self, object_type, payload, process=None, **headers):
        process = process or PROCESS_BY_TYPE.get(object_type, "fulfillment")
        headers = dict(
            {"type": object_type, "object-id": "OBJ1", "event-stamp": "1765530000000"},
            **headers,
        )
        with trap_jobs() as trap:
            event = self.event_model._receive(
                self.backend.id, process, headers, payload
            )
            trap.assert_jobs_count(1, only=event._process)
            trap.perform_enqueued_jobs()
        return event

    def test_backend_token(self):
        token = self.backend.webhook_token
        self.assertTrue(token)
        self.assertTrue(self.backend.support_webhook)
        self.assertTrue(
            self.backend.webhook_auto_export_url.endswith(
                f"/toursolver/webhook/{token}/auto"
            )
        )
        self.assertTrue(
            self.backend.webhook_manual_export_url.endswith(
                f"/toursolver/webhook/{token}/manual"
            )
        )
        self.assertTrue(
            self.backend.webhook_fulfillment_url.endswith(
                f"/toursolver/webhook/{token}/fulfillment"
            )
        )
        backend_model = self.env["toursolver.backend"]
        backend_id = self.backend.id
        self.assertEqual(
            backend_model._get_webhook_backend_id(token, "auto"), backend_id
        )
        with mute_logger(BACKEND_LOGGER):
            self.assertFalse(backend_model._get_webhook_backend_id("wrong", "auto"))
            self.assertFalse(backend_model._get_webhook_backend_id(False, "auto"))
            self.assertFalse(backend_model._get_webhook_backend_id(token, "unknown"))
        self.backend.action_generate_webhook_token()
        new_token = self.backend.webhook_token
        self.assertNotEqual(new_token, token)
        self.assertEqual(
            backend_model._get_webhook_backend_id(new_token, "auto"), backend_id
        )
        with mute_logger(BACKEND_LOGGER):
            self.assertFalse(backend_model._get_webhook_backend_id(token, "auto"))
        self.backend.active = False
        with mute_logger(BACKEND_LOGGER):
            self.assertFalse(backend_model._get_webhook_backend_id(new_token, "auto"))

    def test_enable_processes(self):
        backend = self.backend
        backend.write({"webhook_auto_export": False, "webhook_manual_export": False})
        self.assertTrue(backend.support_webhook)
        self.assertFalse(backend.webhook_auto_export_url)
        self.assertFalse(backend.webhook_manual_export_url)
        self.assertTrue(backend.webhook_fulfillment_url)
        token = backend.webhook_token
        get_backend_id = self.env["toursolver.backend"]._get_webhook_backend_id
        with mute_logger(BACKEND_LOGGER):
            self.assertFalse(get_backend_id(token, "auto"))
            self.assertFalse(get_backend_id(token, "manual"))
        self.assertEqual(get_backend_id(token, "fulfillment"), backend.id)
        backend.webhook_fulfillment = False
        self.assertFalse(backend.support_webhook)
        self.assertFalse(backend.webhook_fulfillment_url)
        with mute_logger(BACKEND_LOGGER):
            self.assertFalse(get_backend_id(token, "fulfillment"))
        backend.webhook_manual_export = True
        self.assertEqual(get_backend_id(token, "manual"), backend.id)

    def test_token_generated_on_enable(self):
        backend = self.env["toursolver.backend"].create({"name": "Other backend"})
        self.assertFalse(backend.sudo().webhook_token)
        backend.webhook_manual_export = True
        self.assertTrue(backend.sudo().webhook_token)

    def test_request_options(self):
        options = self.task._prepare_request_options()
        self.assertEqual(options["sendResultToWebhook"], "TOURS")
        self.assertTrue(self.task._is_result_pushed())
        # The other webhooks don't push the result of the optimization
        self.backend.webhook_auto_export = False
        options = self.task._prepare_request_options()
        self.assertNotIn("sendResultToWebhook", options)
        self.assertFalse(self.task._is_result_pushed())

    def test_type_not_matching_process(self):
        """An URL registered for the wrong process into TourSolver"""
        result = self._fake_tours_result(self.task)
        event = self._receive("OPTIMIZATION_RESULT_AUTO", result, process="manual")
        self.assertEqual(event.state, "ignored")
        self.assertFalse(event.task_id)
        self.assertIn("OPTIMIZATION_RESULT_MANUAL", event.error_message)

    def test_type_header_missing(self):
        """The type of the event is given by its webhook"""
        visit = self.tour.visit_ids[:1]
        event = self._receive(
            "",
            {
                "status": "STARTED",
                "simulationId": "SIMU1",
                "order": {"id": visit.stop_id},
            },
            process="fulfillment",
        )
        self.assertEqual(event.object_type, "FULFILLMENT")
        self.assertEqual(event.state, "done")
        self.assertEqual(visit.fulfillment_status, "STARTED")

    def test_fulfillment(self):
        visit = self.tour.visit_ids[:1]
        event = self._receive(
            "FULFILLMENT",
            {
                "id": "operational-1",
                "status": "STARTED",
                "simulationId": "SIMU1",
                "operationalResourceId": "d1@email.com",
                "order": {"id": visit.stop_id},
                "achievementStart": 1765530000000,
            },
        )
        self.assertEqual(event.state, "done")
        self.assertEqual(event.visit_ids, visit)
        self.assertEqual(
            event.event_date, fields.Datetime.to_datetime("2025-12-12 09:00:00")
        )
        self.assertEqual(visit.fulfillment_status, "STARTED")

    def test_fulfillment_unknown_order(self):
        event = self._receive(
            "FULFILLMENT", {"status": "STARTED", "simulationId": "SIMU1", "order": {}}
        )
        self.assertEqual(event.state, "ignored")
        self.assertTrue(event.error_message)

    def test_optimization_result(self):
        order_ids = [v.stop_id for v in self.tour.visit_ids]
        result = self._fake_tours_result(self.task, order_ids=list(reversed(order_ids)))
        event = self._receive("OPTIMIZATION_RESULT_AUTO", result)
        self.assertEqual(event.state, "done")
        self.assertEqual(event.task_id, self.task)
        self.assertEqual(
            self.tour.visit_ids.sorted("sequence").mapped("stop_id"),
            list(reversed(order_ids)),
        )

    def test_optimization_result_pushed_from_ui(self):
        """A simulation optimized again into the UI has another taskId: the
        simulation is given by the status of this task"""
        result = self._fake_tours_result(self.task)
        result["taskId"] = "task-from-the-ui"
        status = self._status_result(
            simulation_ref=self.task.simulation_id.toursolver_id
        )
        with self._patch_api("_api_status", return_value=status) as api_status:
            event = self._receive("OPTIMIZATION_RESULT_MANUAL", result)
        api_status.assert_called_once_with("task-from-the-ui")
        self.assertEqual(event.state, "done")
        self.assertEqual(event.task_id, self.task)

    def test_optimization_result_pushed_from_ui_unavailable(self):
        """The event is processed again when TourSolver is available"""
        result = self._fake_tours_result(self.task)
        result["taskId"] = "task-from-the-ui"
        with trap_jobs():
            event = self.event_model._receive(
                self.backend.id,
                "manual",
                {"type": "OPTIMIZATION_RESULT_MANUAL", "object-id": "OBJ1"},
                result,
            )
        error = ToursolverTemporaryError("Too many requests", retry_after=60)
        with self._patch_api("_api_status", side_effect=error), self.assertRaises(
            RetryableJobError
        ) as retry:
            event._process()
        self.assertEqual(retry.exception.seconds, 60)
        self.assertEqual(event.state, "pending")

    def test_optimization_result_before_polling(self):
        """The result is pushed before the status has been polled"""
        partner = self.env["res.partner"].create({"name": "Customer"})
        task = self.task.copy(
            {
                "picking_ids": [(6, 0, self._create_picking(partner).ids)],
                "delivery_resource_ids": [(6, 0, self.resource_1.ids)],
                "task_id": "other_task_id",
                "toursolver_status": "running",
                "simulation_id": False,
            }
        )
        self.assertEqual(task.state, "in_progress")
        result = self._fake_tours_result(task)
        # The status gives the simulation id, needed to match the fulfillment
        with self._patch_api(
            "_api_status", return_value=self._status_result(simulation_ref="SIMU2")
        ) as status:
            event = self._receive("OPTIMIZATION_RESULT_AUTO", result)
        status.assert_called_once_with("other_task_id")
        self.assertEqual(event.task_id, task)
        self.assertEqual(task.state, "done")
        self.assertTrue(task.shipment_advice_ids)
        self.assertEqual(task.simulation_id.toursolver_id, "SIMU2")

    def test_optimization_result_simulation_unknown(self):
        """The result is applied even if the simulation id can't be read"""
        partner = self.env["res.partner"].create({"name": "Customer"})
        task = self.task.copy(
            {
                "picking_ids": [(6, 0, self._create_picking(partner).ids)],
                "delivery_resource_ids": [(6, 0, self.resource_1.ids)],
                "task_id": "other_task_id",
                "toursolver_status": "running",
                "simulation_id": False,
            }
        )
        with self._patch_api(
            "_api_status", side_effect=ToursolverTemporaryError("Too many requests")
        ), mute_logger("TourSolver Connexion"):
            self._receive("OPTIMIZATION_RESULT_AUTO", self._fake_tours_result(task))
        self.assertEqual(task.state, "done")
        self.assertTrue(task.simulation_id)
        self.assertFalse(task.simulation_id.toursolver_id)

    def test_optimization_result_error(self):
        event = self._receive(
            "OPTIMIZATION_RESULT_AUTO",
            {"status": "ERROR", "message": "boom", "taskId": self.task.task_id},
        )
        self.assertEqual(event.state, "done")
        self.assertEqual(self.task.state, "error")
        self.assertEqual(self.task.toursolver_error_message, "boom")

    def test_optimization_result_unknown_task(self):
        with self._patch_api(
            "_api_status", side_effect=ToursolverApiError("Unknown task")
        ):
            event = self._receive(
                "OPTIMIZATION_RESULT_AUTO", {"status": "OK", "taskId": "unknown"}
            )
        self.assertEqual(event.state, "ignored")
        self.assertFalse(event.task_id)

    def test_unknown_type(self):
        event = self._receive("SOMETHING_ELSE", {"id": 1})
        self.assertEqual(event.state, "ignored")

    def test_failure_and_retry(self):
        result = self._fake_tours_result(self.task)
        task_class = type(self.task)
        with patch.object(
            task_class, "_apply_optimization_result", side_effect=ValueError("ko")
        ):
            event = self._receive("OPTIMIZATION_RESULT_AUTO", result)
        self.assertEqual(event.state, "failed")
        self.assertIn("ko", event.error_message)
        # the changes made before the failure are rolled back
        self.assertFalse(event.task_id)
        self.backend.invalidate_recordset(["webhook_event_failed_count"])
        self.assertEqual(self.backend.webhook_event_failed_count, 1)
        with trap_jobs() as trap:
            event.button_process()
            trap.assert_jobs_count(1)
            trap.perform_enqueued_jobs()
        self.assertEqual(event.state, "done")
        self.assertFalse(event.error_message)
        self.backend.invalidate_recordset(["webhook_event_failed_count"])
        self.assertEqual(self.backend.webhook_event_failed_count, 0)

    @contextmanager
    def _days_ago(self, days):
        past = fields.Datetime.now() - timedelta(days=days)
        with freeze_time(past), patch.object(self.env.cr, "now", lambda: past):
            yield

    def test_gc(self):
        self.backend.webhook_event_retention_days = 10
        with self._days_ago(11):
            old = self._receive("SOMETHING_ELSE", {"id": 1})
            failed = old.copy({"state": "failed"})
            pending = old.copy({"state": "pending"})
        with self._days_ago(9):
            recent = old.copy({"state": "ignored"})
        self.event_model._gc_processed_events()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(failed.exists())
        self.assertTrue(pending.exists())

    def test_gc_keep_all(self):
        self.backend.webhook_event_retention_days = 0
        with self._days_ago(1000):
            event = self._receive("SOMETHING_ELSE", {"id": 1})
        self.event_model._gc_processed_events()
        self.assertTrue(event.exists())
