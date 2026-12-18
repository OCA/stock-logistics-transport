# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from unittest.mock import patch

import requests

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

from ..exceptions import ToursolverApiError, ToursolverTemporaryError
from .common import load_fixture

API_URL = "https://geoservices.geoconcept.com/ToursolverCloud/api/ts/toursolver/"


def make_response(status_code=200, data=None, content=None, headers=None):
    response = requests.Response()
    response.status_code = status_code
    response.reason = "Error" if status_code >= 400 else "OK"
    response.headers.update(headers or {})
    if content is None:
        content = json.dumps(data).encode() if data is not None else b""
    response._content = content
    response.url = API_URL
    return response


class TestToursolverBackend(TransactionCase):
    """Tests of the HTTP layer: the ``_api_*`` methods and ``_toursolver_call``"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.backend = cls.env["toursolver.task"]._get_default_toursolver_backend()

    def _patch_request(self, **kwargs):
        return patch.object(requests, "request", **kwargs)

    def test_toursolver_url(self):
        expected_query_url = (
            f"{API_URL}test?param1=param_1&param2=param_2&tsCloudApiKey=fake_api_key"
        )
        query_url = self.backend._get_toursolver_url(
            action="test", param1="param_1", param2="param_2"
        )
        self.assertEqual(query_url, expected_query_url)

    def test_not_configured(self):
        self.backend.api_key = False
        with self.assertRaises(ValidationError):
            self.backend._api_status("TASK1")

    def test_get(self):
        status = load_fixture("status_result")
        with self._patch_request(return_value=make_response(data=status)) as request:
            result = self.backend._api_status("TASK1")
        self.assertEqual(result, status)
        request.assert_called_once_with(
            "GET",
            f"{API_URL}status?taskId=TASK1&tsCloudApiKey=fake_api_key",
            json=None,
            headers={"Accept": "application/json"},
            timeout=(self.backend.connection_timeout, self.backend.read_timeout),
        )

    def test_post(self):
        optimize_result = load_fixture("optimize_result")
        optimize_request = {"orders": [{"id": "1_delivery"}]}
        with self._patch_request(
            return_value=make_response(data=optimize_result)
        ) as request:
            result = self.backend._api_optimize(optimize_request)
        self.assertEqual(result, optimize_result)
        method, url = request.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(url, f"{API_URL}optimize?tsCloudApiKey=fake_api_key")
        self.assertEqual(request.call_args.kwargs["json"], optimize_request)

    def test_empty_params_are_not_sent(self):
        with self._patch_request(
            return_value=make_response(data={"status": "OK"})
        ) as request:
            self.backend._api_fulfillment(user_login="d1@email.com")
        __, url = request.call_args.args
        self.assertEqual(
            url,
            f"{API_URL}fulfillment?userLogin=d1%40email.com&tsCloudApiKey=fake_api_key",
        )

    @mute_logger("TourSolver Connexion")
    def test_http_error(self):
        response = make_response(403, content=b"Invalid api key")
        with self._patch_request(return_value=response), self.assertRaises(
            ToursolverApiError
        ) as error:
            self.backend._api_optimize({})
        message = error.exception.args[0]
        self.assertIn("403 Client Error", message)
        self.assertIn("Invalid api key", message)
        self.assertNotIsInstance(error.exception, ToursolverTemporaryError)

    @mute_logger("TourSolver Connexion")
    def test_throttled(self):
        response = make_response(
            429, content=b"Too many requests", headers={"Retry-After": "120"}
        )
        with self._patch_request(return_value=response), self.assertRaises(
            ToursolverTemporaryError
        ) as error:
            self.backend._api_optimize({})
        self.assertIn("Too many requests", error.exception.args[0])
        self.assertEqual(error.exception.retry_after, 120)

    @mute_logger("TourSolver Connexion")
    def test_unavailable(self):
        """The delay before retrying is unknown without Retry-After header"""
        with self._patch_request(return_value=make_response(503)), self.assertRaises(
            ToursolverTemporaryError
        ) as error:
            self.backend._api_optimize({})
        self.assertIsNone(error.exception.retry_after)

    @mute_logger("TourSolver Connexion")
    def test_gateway_error(self):
        """Only an idempotent call failing on the gateway is retried"""
        with self._patch_request(return_value=make_response(504)):
            with self.assertRaises(ToursolverTemporaryError):
                self.backend._api_status("TASK1")
            with self.assertRaises(ToursolverApiError) as error:
                self.backend._api_optimize({})
        self.assertNotIsInstance(error.exception, ToursolverTemporaryError)

    @mute_logger("TourSolver Connexion")
    def test_connection_error(self):
        with self._patch_request(
            side_effect=requests.ConnectionError("Connection refused")
        ), self.assertRaises(ToursolverTemporaryError) as error:
            self.backend._api_optimize({})
        self.assertEqual(error.exception.args[0], "Connection refused")

    @mute_logger("TourSolver Connexion")
    def test_read_timeout(self):
        """A request sent without answer is only retried if idempotent"""
        with self._patch_request(side_effect=requests.ReadTimeout("Read timed out")):
            with self.assertRaises(ToursolverTemporaryError):
                self.backend._api_status("TASK1")
            with self.assertRaises(ToursolverApiError) as error:
                self.backend._api_optimize({})
        self.assertNotIsInstance(error.exception, ToursolverTemporaryError)
        self.assertIn("may have been processed", error.exception.args[0])

    @mute_logger("TourSolver Connexion")
    def test_error_status(self):
        """TourSolver answers 200 with an error status"""
        response = make_response(data=load_fixture("optimize_result_error"))
        with self._patch_request(return_value=response), self.assertRaises(
            ToursolverApiError
        ) as error:
            self.backend._api_optimize({})
        self.assertEqual(error.exception.args[0], "no orders found")
