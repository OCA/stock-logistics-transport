# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
import logging
import traceback
from datetime import datetime, timedelta

from psycopg2 import OperationalError

from odoo import _, api, fields, models

from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.shipment_advice_planner_toursolver.exceptions import (
    ToursolverApiError,
    ToursolverTemporaryError,
)
from odoo.addons.shipment_advice_planner_toursolver.models.toursolver_visit import (
    _epoch_ms_to_datetime,
)

_logger = logging.getLogger(__name__)


class ToursolverWebhookEvent(models.Model):
    """An event pushed by TourSolver to the webhook of a backend.

    Events are stored as received then processed in a queue job, so that
    TourSolver gets an immediate answer and a failed event can be inspected
    and processed again.
    """

    _name = "toursolver.webhook.event"
    _description = "TourSolver Webhook Event"
    _order = "id desc"

    backend_id = fields.Many2one(
        "toursolver.backend", required=True, ondelete="cascade", readonly=True
    )
    process = fields.Selection(
        selection="_selection_process",
        required=True,
        readonly=True,
        help="Webhook that received the event",
    )
    event_type = fields.Char(readonly=True, help="'event-type' header")
    object_type = fields.Char(
        readonly=True,
        help="'type' header: FULFILLMENT, OPTIMIZATION_RESULT_MANUAL, ...",
    )
    object_id = fields.Char(readonly=True, help="'object-id' header")
    event_creator = fields.Char(readonly=True, help="'event-creator' header")
    event_date = fields.Datetime(readonly=True, help="'event-stamp' header")
    payload = fields.Json(readonly=True, string="Payload JSON")
    payload_text = fields.Text(compute="_compute_payload_text", string="Payload")
    state = fields.Selection(
        [
            ("pending", "Pending"),
            ("done", "Done"),
            ("ignored", "Ignored"),
            ("failed", "Failed"),
        ],
        default="pending",
        required=True,
        readonly=True,
    )
    processed_date = fields.Datetime(readonly=True)
    error_message = fields.Text(readonly=True)
    task_id = fields.Many2one(
        "toursolver.task",
        readonly=True,
        ondelete="set null",
        help="Task that processed the optimization result",
    )
    visit_ids = fields.Many2many(
        "toursolver.visit",
        readonly=True,
        help="Visits updated by the fulfillment event",
    )

    def name_get(self):
        return [
            (rec.id, f"{rec.object_type or '?'} {rec.object_id or ''}") for rec in self
        ]

    def _compute_payload_text(self):
        for rec in self:
            rec.payload_text = json.dumps(rec.payload, indent=2) if rec.payload else ""

    @api.model
    def _prepare_vals_from_request(self, backend_id, process, headers, payload):
        stamp = headers.get("event-stamp")
        event_date = False
        if stamp and stamp.isdigit():
            event_date = _epoch_ms_to_datetime(int(stamp))
        return {
            "backend_id": backend_id,
            "process": process,
            "event_type": (headers.get("event-type") or "").upper(),
            "object_type": (headers.get("type") or "").upper()
            or self._get_expected_object_type(process),
            "object_id": headers.get("object-id"),
            "event_creator": headers.get("event-creator"),
            "event_date": event_date,
            "payload": payload,
        }

    @api.model
    def _selection_process(self):
        backend_model = self.env["toursolver.backend"]
        return [
            (process, backend_model._fields[values["field"]].string)
            for process, values in backend_model._get_webhook_processes().items()
        ]

    @api.model
    def _get_expected_object_type(self, process):
        """Return the type of the events sent to the webhook of a process"""
        values = self.env["toursolver.backend"]._get_webhook_processes().get(process)
        return values["event_type"] if values else False

    @api.model
    def _receive(self, backend_id, process, headers, payload):
        """Store an event received by the webhook of a process and enqueue
        its processing"""
        event = self.create(
            self._prepare_vals_from_request(backend_id, process, headers, payload)
        )
        event._enqueue_process().delay()
        return event

    def _enqueue_process(self, **job_options):
        """Return the job processing the event (not delayed)

        :param job_options: options of the job (priority, eta, ...)
        """
        self.ensure_one()
        job_options = job_options.copy()
        job_options.setdefault(
            "description",
            _(
                "Process the TourSolver webhook event %(event)s",
                event=self.display_name,
            ),
        )
        return self.delayable(**job_options)._process()

    def button_process(self):
        self.filtered(lambda e: e.state != "done").write(
            {"state": "pending", "error_message": False}
        )
        for event in self.filtered(lambda e: e.state == "pending"):
            event._enqueue_process().delay()
        return True

    def _process(self):
        """Process the event (queue job)"""
        self.ensure_one()
        if self.state != "pending":
            return
        try:
            with self.env.cr.savepoint():
                handled = self._dispatch()
        except (RetryableJobError, OperationalError):
            # concurrent update: let queue_job retry
            raise
        except Exception as error:
            _logger.exception("Failed to process TourSolver webhook event %s", self.id)
            self.write(
                {
                    "state": "failed",
                    "error_message": f"{error}\n\n{traceback.format_exc()}",
                    "processed_date": fields.Datetime.now(),
                }
            )
            return
        self.write(
            {
                "state": "done" if handled else "ignored",
                "processed_date": fields.Datetime.now(),
            }
        )

    def _dispatch(self):
        """Process the event according to its type.

        Return a falsy value when the event has been ignored. Override to
        handle other event types.
        """
        expected_type = self._get_expected_object_type(self.process)
        if self.object_type != expected_type:
            # e.g. an URL registered for the wrong process into TourSolver
            self.error_message = _(
                "%(object_type)s event received by the %(process)s webhook, "
                "which expects %(expected_type)s events.",
                object_type=self.object_type or "?",
                process=self.process,
                expected_type=expected_type,
            )
            return False
        if self.process == "fulfillment":
            return self._handle_fulfillment()
        if self.process in ("auto", "manual"):
            return self._handle_optimization_result()
        _logger.info("TourSolver webhook event type %s ignored", self.object_type)
        return False

    def _handle_fulfillment(self):
        """The payload is an ``OperationalOrder``"""
        visits = self.env["toursolver.visit"]._update_fulfillment(
            self.backend_id, [self.payload]
        )
        self.visit_ids = [fields.Command.link(v.id) for v in visits]
        if not visits:
            self.error_message = _("No matching visit or older status.")
        return visits

    def _find_task(self):
        """Return the task that requested the optimization result.

        A simulation optimized again into the TourSolver UI then pushed has
        another taskId: it's matched through its simulationId.
        """
        payload = self.payload
        task_model = self.env["toursolver.task"]
        domain = [("toursolver_backend_id", "=", self.backend_id.id)]
        if payload.get("taskId"):
            task = task_model.search(
                domain + [("task_id", "=", payload["taskId"])], limit=1
            )
            if task:
                return task
        simulation_ref = self._get_simulation_ref()
        if simulation_ref:
            return task_model.search(
                domain
                + [
                    ("simulation_id.toursolver_id", "=", simulation_ref),
                    ("state", "=", "done"),
                ],
                order="id desc",
                limit=1,
            )
        return task_model

    def _get_simulation_ref(self):
        """Return the id of the simulation of the optimization result.

        An ``OptimToursResult`` doesn't give it: it's read from the status of
        its optimization task.

        :raise RetryableJobError: if TourSolver is temporarily unavailable
        """
        payload = self.payload
        if payload.get("simulationId") or not payload.get("taskId"):
            return payload.get("simulationId")
        try:
            status = self.backend_id._api_status(payload["taskId"])
        except ToursolverTemporaryError as error:
            raise RetryableJobError(
                str(error.args[0]), seconds=error.retry_after
            ) from error
        except ToursolverApiError as error:
            # e.g. an optimization launched outside Odoo
            _logger.info(
                "Status of the TourSolver task %s unavailable: %s",
                payload["taskId"],
                error.args[0],
            )
            return None
        return status.get("simulationId")

    def _handle_optimization_result(self):
        """The payload is an ``OptimToursResult``.

        It's processed by the task it belongs to, exactly as when the result
        is polled.
        """
        task = self._find_task()
        if not task:
            self.error_message = _("No matching TourSolver task.")
            return False
        self.task_id = task
        payload = self.payload
        if payload.get("status") == "ERROR":
            task._mark_failed(payload.get("message"))
        else:
            task._apply_optimization_result(payload)
        return task

    @api.autovacuum
    def _gc_processed_events(self):
        """Delete the processed events older than the retention of their
        backend. Failed and pending events are kept."""
        backends = (
            self.env["toursolver.backend"]
            .with_context(active_test=False)
            .search([("webhook_event_retention_days", ">", 0)])
        )
        now = datetime.now()
        for backend in backends:
            limit = now - timedelta(days=backend.webhook_event_retention_days)
            self.search(
                [
                    ("backend_id", "=", backend.id),
                    ("state", "in", ("done", "ignored")),
                    ("create_date", "<", limit),
                ]
            ).unlink()
