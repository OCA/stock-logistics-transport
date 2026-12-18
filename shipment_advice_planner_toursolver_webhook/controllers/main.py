# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
import logging

from odoo import SUPERUSER_ID, http
from odoo.http import request

from ..models.toursolver_backend import WEBHOOK_ROUTE

_logger = logging.getLogger(__name__)


class ToursolverWebhookController(http.Controller):
    """Receive the events pushed by TourSolver.

    TourSolver doesn't sign its webhook calls: the backend is identified and
    authenticated by the secret token of the URL registered into TourSolver.
    Each process (automatic export, manual export, fulfillment) has its own
    URL, enabled on the backend. The event is stored then processed in a
    queue job.
    """

    @http.route(
        WEBHOOK_ROUTE + "/<string:token>/<string:process>",
        type="http",
        auth="none",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def toursolver_webhook(self, token, process, **kwargs):
        env = request.env(user=SUPERUSER_ID)
        backend_id = env["toursolver.backend"]._get_webhook_backend_id(token, process)
        if not backend_id:
            return self._response({"status": "error", "message": "Not found"}, 404)
        try:
            payload = json.loads(request.httprequest.get_data() or b"null")
        except ValueError:
            return self._response(
                {"status": "error", "message": "Invalid JSON payload"}, 400
            )
        if not isinstance(payload, dict):
            return self._response(
                {"status": "error", "message": "Invalid JSON payload"}, 400
            )
        event = env["toursolver.webhook.event"]._receive(
            backend_id, process, request.httprequest.headers, payload
        )
        _logger.info("TourSolver webhook event %s received", event.display_name)
        return self._response({"status": "ok"})

    @staticmethod
    def _response(data, status=200):
        return request.make_response(
            json.dumps(data),
            headers=[("Content-Type", "application/json")],
            status=status,
        )
