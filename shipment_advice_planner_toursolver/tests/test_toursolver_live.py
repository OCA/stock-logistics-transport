# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Tests calling the real TourSolver API.

They are not run by default. To run them::

    TOURSOLVER_API_KEY=<key> odoo ... --test-tags toursolver_live

Set ``TOURSOLVER_URL`` to use another endpoint than the default backend one,
and ``TOURSOLVER_RECORD_FIXTURES=1`` to store the responses of the API as the
fixtures of the other tests (see ``fixtures/README.md``).

TourSolver doesn't like being called too often: the calls are spaced by
``TOURSOLVER_CALL_INTERVAL`` seconds (default 3), the status is polled every
``TOURSOLVER_POLL_INTERVAL`` seconds (default 10) once the optimization
duration has elapsed, and throttled calls (HTTP 429/503) are retried after the
delay given by the service.
"""

import json
import logging
import os
import time
import unittest
from datetime import datetime, time as day_time
from unittest import mock
from urllib.parse import urlparse

import requests

from odoo import Command, fields
from odoo.tests import tagged

from .common import FIXTURES_DIR, TestShipmentAdvicePlannerToursolverCommon

COUNTRY = "base.be"
# Coordinates of the depot and customers in Brussels, Belgium
DEPOT_LOCATION = (50.8466, 4.3528)
# Coordinates of the customers around Brussels, Belgium
CUSTOMER_LOCATIONS = [
    (50.8503, 4.3517),
    (50.8333, 4.3667),
    (50.8650, 4.3400),
    (50.8200, 4.3900),
    (50.8790, 4.3700),
]
CALL_INTERVAL = 3
POLL_INTERVAL = 10
WORK_START_TIME = day_time(8, 30)
OPTIMIZATION_DURATION = 10
OPTIMIZATION_TIMEOUT = 300
MAX_RETRIES = 3
RETRY_DELAY = 30

_logger = logging.getLogger(__name__)


@tagged("-standard", "-at_install", "post_install", "toursolver_live")
class TestToursolverLive(TestShipmentAdvicePlannerToursolverCommon):
    """Live tests for the TourSolver integration.

    Running live tests against the TourSolver API with VCR was unreliable since
    some delays were required between API calls, making VCR unreliable. Therefore,
    we replaced VCR with live API calls in these tests where we ensure proper handling
    of throttling, polling, and delays between API calls and we record the responses
    which can then be used for assertions in the tests.
    """

    block_api_calls = False

    @classmethod
    def setUpClass(cls):
        api_key = os.environ.get("TOURSOLVER_API_KEY")
        if not api_key:
            raise unittest.SkipTest("TOURSOLVER_API_KEY is not set")
        super().setUpClass()
        backend = cls.env["toursolver.task"]._get_default_toursolver_backend()
        backend.write(
            {
                "api_key": api_key,
                "url": os.environ.get("TOURSOLVER_URL") or backend.url,
                # keep the optimization short
                "duration": OPTIMIZATION_DURATION,
                # the orders can be visited all day long, see WORK_START_TIME
                "partner_default_delivery_window_start": 8.0,
                "partner_default_delivery_window_end": 17.0,
            }
        )
        cls.backend = backend
        cls.env.company.country_id = cls.env.ref(COUNTRY)
        cls.record_fixtures = bool(os.environ.get("TOURSOLVER_RECORD_FIXTURES"))

    def setUp(self):
        super().setUp()
        # the raw JSON responses of the API, by action
        self.responses = {}

        # We patch the requests.request method to record the API responses
        # and ensure a delay between API calls
        send_request = requests.request

        def recording_request(method, url, **kwargs):
            action = urlparse(url).path.rsplit("/", 1)[-1]
            response = self._throttled_call(send_request, method, url, **kwargs)
            try:
                self.responses[action] = response.json()
            except ValueError:
                self.responses[action] = response.text
            return response

        patcher = mock.patch.object(requests, "request", recording_request)
        patcher.start()
        self.addCleanup(patcher.stop)

        # Ensure we start the tour in the morning within the working hours
        start = datetime.combine(
            fields.Datetime.context_timestamp(self.backend, datetime.now()).date(),
            WORK_START_TIME,
        )
        patcher = mock.patch.object(
            type(self.backend), "_get_work_start_time", return_value=start
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    _last_call = 0.0

    def _throttled_call(self, send_request, method, url, **kwargs):
        """Call the API taking care of throttling and retries"""
        for attempt in range(MAX_RETRIES + 1):
            wait = TestToursolverLive._last_call + CALL_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                response = send_request(method, url, **kwargs)
            finally:
                TestToursolverLive._last_call = time.monotonic()
            if response.status_code not in (429, 503) or attempt == MAX_RETRIES:
                return response
            delay = self._get_retry_delay(response)
            _logger.warning(
                "TourSolver throttled %s (HTTP %s), retrying in %ss",
                url,
                response.status_code,
                delay,
            )
            time.sleep(delay)

    def _get_retry_delay(self, response):
        try:
            return float(response.headers["Retry-After"])
        except (KeyError, ValueError):
            return RETRY_DELAY

    def _locate_partners(self, task):
        # We write the depot location to the warehouse partner and customer locations
        # to the order partners to ensure they have the correct locations for optimization
        lat, lon = DEPOT_LOCATION
        task.warehouse_id.partner_id.write(
            {"partner_latitude": lat, "partner_longitude": lon}
        )
        for order, (lat, lon) in zip(task._get_orders(), CUSTOMER_LOCATIONS):
            order.partner.write(
                {
                    "partner_latitude": lat,
                    "partner_longitude": lon,
                    # visited within the default delivery window
                    "toursolver_delivery_window_ids": [Command.clear()],
                }
            )

    def _keep_located_orders(self, task):
        orders = task._get_orders()[: len(CUSTOMER_LOCATIONS)]
        task.picking_ids = [p.id for order in orders for p in order.pickings]

    def _wait_optimization(self, task):
        deadline = time.monotonic() + OPTIMIZATION_DURATION + OPTIMIZATION_TIMEOUT
        time.sleep(OPTIMIZATION_DURATION)
        while True:
            task.button_check_status()
            if task.state != "in_progress":
                return
            status = self.responses["status"]
            _logger.info(
                "TourSolver task %s is %s (position in queue: %s)",
                task.task_id,
                status.get("optimizeStatus"),
                status.get("positionInQueue"),
            )
            self.assertLess(time.monotonic(), deadline, "Optimization timeout")
            time.sleep(POLL_INTERVAL)

    def _record_fixture(self, name, data):
        if not self.record_fixtures:
            return
        if data.get("token"):
            # gives access to the optimization: not to be published
            data = dict(data, token="FAKE_TOKEN")
        with open(FIXTURES_DIR / f"{name}.json", "w") as fixture:
            json.dump(data, fixture, indent=2)
            fixture.write("\n")

    def test_optimization(self):
        task = self._create_task()
        self._keep_located_orders(task)
        self._locate_partners(task)

        task.button_send_request()
        self.assertEqual(task.state, "in_progress", task.toursolver_error_message)
        self.assertTrue(task.task_id)
        self._record_fixture("optimize_result", self.responses["optimize"])

        self._wait_optimization(task)
        self.assertEqual(task.state, "success", task.toursolver_error_message)
        self._record_fixture("status_result", self.responses["status"])

        task.button_fetch_result()
        result = self.responses["toursResult"]
        self.assertEqual(
            task.state,
            "done",
            "\n".join(
                [task.toursolver_error_message or ""]
                + [
                    f"{order.get('stopID')}: {order.get('reason')}"
                    for order in result.get("unplannedOrders") or []
                ]
            ),
        )
        self._record_fixture("tours_result", result)
        # the simulation id is only given by the status
        self.assertNotIn("simulationId", result)
        self.assertEqual(
            task.simulation_id.toursolver_id, self.responses["status"]["simulationId"]
        )
        self.assertEqual(
            set(task.simulation_id.visit_ids.mapped("stop_id")),
            {order.id for order in task._get_orders()},
        )
        self.assertEqual(task.shipment_advice_ids.planned_picking_ids, task.picking_ids)

    def test_optimization_error(self):
        """An optimization without orders is refused"""
        task = self._create_task()
        task.picking_ids = False
        task.button_send_request()
        self.assertEqual(task.state, "error")
        self.assertTrue(task.toursolver_error_message)
        self._record_fixture("optimize_result_error", self.responses["optimize"])
