# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
import secrets

from odoo import api, fields, models, tools

_logger = logging.getLogger(__name__)

WEBHOOK_ROUTE = "/toursolver/webhook"


class ToursolverBackend(models.Model):
    _inherit = "toursolver.backend"

    webhook_auto_export = fields.Boolean(
        string="Automatic Export Webhook",
        help="Receive the results of the optimizations requested by Odoo. "
        "They no longer need to be polled. Register the URL as 'Webhook for "
        "automatic export' into TourSolver.",
    )
    webhook_manual_export = fields.Boolean(
        string="Manual Export Webhook",
        help="Receive the simulations modified then exported from the "
        "TourSolver UI. Register the URL as 'Webhook for manual export' into "
        "TourSolver.",
    )
    webhook_fulfillment = fields.Boolean(
        string="Fulfillment Webhook",
        help="Receive the progress of the visits made with the TourSolver "
        "mobile application. Register the URL as 'Webhook for visit "
        "fulfillment' into TourSolver.",
    )
    support_webhook = fields.Boolean(
        compute="_compute_support_webhook",
        store=True,
        help="At least one webhook is enabled",
    )
    webhook_token = fields.Char(
        copy=False,
        groups="base.group_system",
        help="Secret part of the webhook URLs. TourSolver doesn't sign the "
        "webhook calls: keep it secret.",
    )
    webhook_auto_export_url = fields.Char(
        compute="_compute_webhook_urls",
        groups="base.group_system",
        string="Automatic Export URL",
    )
    webhook_manual_export_url = fields.Char(
        compute="_compute_webhook_urls",
        groups="base.group_system",
        string="Manual Export URL",
    )
    webhook_fulfillment_url = fields.Char(
        compute="_compute_webhook_urls",
        groups="base.group_system",
        string="Fulfillment URL",
    )
    webhook_event_retention_days = fields.Integer(
        default=30,
        help="Number of days the processed webhook events are kept. Failed "
        "events are never deleted. Set 0 to keep all the events.",
    )
    webhook_event_ids = fields.One2many("toursolver.webhook.event", "backend_id")
    webhook_event_failed_count = fields.Integer(
        compute="_compute_webhook_event_failed_count"
    )

    @api.model
    def _get_webhook_processes(self):
        """Return the webhook processes by the last segment of their route.

        Each process is enabled by a boolean field (``field``), gives its
        URL in the ``<field>_url`` field and receives the events of the given
        type (``event_type``: 'type' header of the calls). Override to add a
        process.
        """
        return {
            "auto": {
                "field": "webhook_auto_export",
                "event_type": "OPTIMIZATION_RESULT_AUTO",
            },
            "manual": {
                "field": "webhook_manual_export",
                "event_type": "OPTIMIZATION_RESULT_MANUAL",
            },
            "fulfillment": {
                "field": "webhook_fulfillment",
                "event_type": "FULFILLMENT",
            },
        }

    @api.model
    def _get_webhook_process_fields(self):
        return [p["field"] for p in self._get_webhook_processes().values()]

    @api.depends(lambda self: self._get_webhook_process_fields())
    def _compute_support_webhook(self):
        process_fields = self._get_webhook_process_fields()
        for rec in self:
            rec.support_webhook = any(rec[field] for field in process_fields)

    @api.depends(lambda self: ["webhook_token"] + self._get_webhook_process_fields())
    def _compute_webhook_urls(self):
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        processes = self._get_webhook_processes()
        for rec in self:
            for process, values in processes.items():
                field = values["field"]
                url = False
                if rec.webhook_token and rec[field]:
                    url = f"{base_url}{WEBHOOK_ROUTE}/{rec.webhook_token}/{process}"
                rec[f"{field}_url"] = url

    def _compute_webhook_event_failed_count(self):
        data = self.env["toursolver.webhook.event"].read_group(
            [("backend_id", "in", self.ids), ("state", "=", "failed")],
            ["backend_id"],
            ["backend_id"],
        )
        counts = {d["backend_id"][0]: d["backend_id_count"] for d in data}
        for rec in self:
            rec.webhook_event_failed_count = counts.get(rec.id, 0)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._ensure_webhook_token()
        self.clear_caches()
        return records

    def write(self, vals):
        res = super().write(vals)
        process_fields = self._get_webhook_process_fields()
        if any(vals.get(field) for field in process_fields):
            self._ensure_webhook_token()
        if {"active", "webhook_token", *process_fields} & set(vals):
            self.clear_caches()
        return res

    def unlink(self):
        res = super().unlink()
        self.clear_caches()
        return res

    def _ensure_webhook_token(self):
        for rec in self.sudo().filtered(
            lambda r: r.support_webhook and not r.webhook_token
        ):
            rec.webhook_token = secrets.token_urlsafe(32)

    def action_generate_webhook_token(self):
        """Generate a new token: the URLs must be registered again into
        TourSolver"""
        for rec in self.sudo():
            rec.webhook_token = secrets.token_urlsafe(32)
        return True

    def action_view_webhook_events(self):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "shipment_advice_planner_toursolver_webhook."
            "toursolver_webhook_event_act_window"
        )
        action["domain"] = [("backend_id", "in", self.ids)]
        return action

    @api.model
    @tools.ormcache()
    def _get_webhook_backend_ids_by_token(self):
        """Return the ids of the backends by token and enabled process.

        ``{token: {process: backend_id}}``.
        """
        processes = self._get_webhook_processes()
        backend_ids_by_token = {}
        backends = self.sudo().search(
            [("support_webhook", "=", True), ("webhook_token", "!=", False)]
        )
        for backend in backends:
            backend_ids_by_token[backend.webhook_token] = {
                process: backend.id
                for process, values in processes.items()
                if backend[values["field"]]
            }
        return backend_ids_by_token

    @api.model
    def _get_webhook_backend_id(self, token, process):
        """Return the id of the backend receiving the events of the given
        process by the webhook URL with the given token, or None if the token
        is unknown or the process isn't enabled.

        It's read from the cache.
        """
        if not token or not isinstance(token, str):
            _logger.warning("TourSolver webhook called without token")
            return None
        backend_ids = self._get_webhook_backend_ids_by_token().get(token)
        if backend_ids is None:
            _logger.warning("TourSolver webhook called with an unknown token")
            return None
        backend_id = backend_ids.get(process)
        if not backend_id:
            _logger.warning(
                "TourSolver webhook %s called but not enabled on the backend",
                process,
            )
        return backend_id
