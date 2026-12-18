# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class ToursolverTask(models.Model):
    _inherit = "toursolver.task"

    def _prepare_request_options(self):
        options = super()._prepare_request_options()
        if self.toursolver_backend_id.webhook_auto_export:
            # TSOptions.sendResultToWebhook: only the result organized by
            # tours can be applied
            options["sendResultToWebhook"] = "TOURS"
        return options

    def _is_result_pushed(self):
        return (
            super()._is_result_pushed()
            or self.toursolver_backend_id.webhook_auto_export
        )
