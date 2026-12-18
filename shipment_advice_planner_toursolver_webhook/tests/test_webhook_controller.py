# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json

from odoo.tests.common import HttpCase, tagged
from odoo.tools import mute_logger

BACKEND_LOGGER = (
    "odoo.addons.shipment_advice_planner_toursolver_webhook.models.toursolver_backend"
)


@tagged("post_install", "-at_install")
class TestToursolverWebhookController(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.backend = cls.env["toursolver.backend"].create(
            {
                "name": "Webhook backend",
                "webhook_auto_export": True,
                "webhook_fulfillment": True,
            }
        )
        cls.webhook_url = f"/toursolver/webhook/{cls.backend.webhook_token}"
        cls.url = f"{cls.webhook_url}/fulfillment"
        cls.events = cls.env["toursolver.webhook.event"]

    def _post(self, url, data, headers=None):
        return self.url_open(
            url,
            data=data,
            headers=dict({"Content-Type": "application/json"}, **(headers or {})),
        )

    def test_receive(self):
        payload = {"status": "STARTED", "order": {"id": "1"}}
        response = self._post(
            self.url,
            json.dumps(payload),
            headers={"type": "FULFILLMENT", "object-id": "OBJ1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        event = self.events.search([("backend_id", "=", self.backend.id)])
        self.assertEqual(len(event), 1)
        self.assertEqual(event.process, "fulfillment")
        self.assertEqual(event.object_type, "FULFILLMENT")
        self.assertEqual(event.object_id, "OBJ1")
        self.assertEqual(event.payload, payload)
        self.assertEqual(event.state, "pending")
        job = self.env["queue.job"].search([("model_name", "=", event._name)])
        self.assertEqual(job.records, event)
        self.assertEqual(job.method_name, "_process")

    @mute_logger(BACKEND_LOGGER)
    def test_wrong_token(self):
        response = self._post("/toursolver/webhook/wrong/fulfillment", "{}")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(self.events.search([("backend_id", "=", self.backend.id)]))

    @mute_logger(BACKEND_LOGGER)
    def test_disabled_backend(self):
        self.backend.write({"webhook_auto_export": False, "webhook_fulfillment": False})
        response = self._post(self.url, "{}")
        self.assertEqual(response.status_code, 404)

    @mute_logger(BACKEND_LOGGER)
    def test_disabled_process(self):
        response = self._post(f"{self.webhook_url}/manual", "{}")
        self.assertEqual(response.status_code, 404)
        response = self._post(f"{self.webhook_url}/unknown", "{}")
        self.assertEqual(response.status_code, 404)
        response = self._post(self.webhook_url, "{}")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(self.events.search([("backend_id", "=", self.backend.id)]))
        response = self._post(
            f"{self.webhook_url}/auto",
            "{}",
            headers={"type": "OPTIMIZATION_RESULT_AUTO"},
        )
        self.assertEqual(response.status_code, 200)
        event = self.events.search([("backend_id", "=", self.backend.id)])
        self.assertEqual(event.process, "auto")

    def test_invalid_payload(self):
        for data in ("not json", "[1, 2]", " "):
            response = self._post(self.url, data)
            self.assertEqual(response.status_code, 400, data)
        self.assertFalse(self.events.search([("backend_id", "=", self.backend.id)]))
