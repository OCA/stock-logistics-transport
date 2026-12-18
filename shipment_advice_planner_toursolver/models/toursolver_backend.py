# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlparse, urlunparse

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..exceptions import ToursolverApiError, ToursolverTemporaryError
from .tools import seconds_to_duration

_logger = logging.getLogger("TourSolver Connexion")

# Date format expected by the TourSolver API for date-time parameters
API_DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
# HTTP status codes of the failures that may be retried: the request has been
# refused (throttling, service unavailable)
TEMPORARY_HTTP_ERRORS = {429, 503}
# HTTP status codes of gateway failures: the request may have been processed,
# only an idempotent call can be retried
GATEWAY_HTTP_ERRORS = {502, 504}
IDEMPOTENT_METHODS = {"GET", "HEAD", "OPTIONS", "PUT", "DELETE"}


class TourSolverBackend(models.Model):
    _name = "toursolver.backend"
    _description = "TourSolver Backend"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    resource_properties_definition = fields.PropertiesDefinition(
        string="Resource Properties"
    )
    url = fields.Char()
    api_key = fields.Char()
    delivery_window_disabled = fields.Boolean()
    partner_default_delivery_window_start = fields.Float(
        default=8.0,
        help="If no delivery winodow specified on the partner this will be used",
    )
    partner_default_delivery_window_end = fields.Float(
        default=17.0,
        help="If no delivery winodow specified on the partner this will be used",
    )
    delivery_duration = fields.Integer(
        string="Fixed time spent delivering a customer",
        help="Duration in seconds needed to deliver a customer",
        default=180,
    )
    duration = fields.Integer(
        string="Optimization process max duration",
        help="Duration in seconds allowed to the computation of the optimization",
    )
    loading_duration = fields.Integer(
        string="Fixed initial loading time", help="Loading time in minutes"
    )
    resource_default_work_penalty = fields.Float(
        string="Resource fixed cost working/hour",
        help="Default value for the cost of a resource working for an hour. "
        "Can be specified on resource level using `travelPenalty`option",
    )
    resource_default_travel_penalty = fields.Float(
        string="Resource fixed cost travelling/hour",
        help="Default value for the The cost for a resource of driving for one distance"
        " unit. Can be specified on resource level using `workPenalty`option",
    )
    definition_id = fields.Many2one(
        comodel_name="toursolver.request.props.definition", readonly=True
    )
    rqst_options_properties = fields.Properties(
        string="Options",
        copy=True,
        definition="definition_id.options_definition",
    )
    rqst_orders_properties = fields.Properties(
        string="Orders Properties",
        copy=True,
        help="Properties to be used in the definition of each order into the optimization "
        "request",
        definition="definition_id.orders_definition",
    )
    advanced_settings = fields.Text(
        help="Advanced settings of the TourSolver engine, one per line (e.g. "
        "'BalancingValue=WORKTIME'). They override the advanced settings "
        "defined into the TourSolver UI (advancedSettings option of the "
        "optimization requests).",
    )
    organization = fields.Char(
        help="Organization identifier as specified in the Toursolver interface. If set, "
        "it's used to define how see the results in the Toursolver interface and to "
        "determine the time zone of the optimization. If not provided, the server will "
        "guess the time zone from the first visit coordinates which will add extra time "
        "to the optimization process."
    )
    connection_timeout = fields.Integer(
        help="Timeout in seconds for the connection to the Toursolver API",
        default=10,
        required=True,
    )
    read_timeout = fields.Integer(
        help="Timeout in seconds for the read operation to the Toursolver API",
        default=10,
        required=True,
    )
    operational_planning_force_export = fields.Boolean(
        string="Replace Existing Operational Planning",
        default=True,
        help="If set, exporting an optimization to the operational planning "
        "replaces any existing operational planning overlapping the period. "
        "Otherwise the export fails in such a case.",
    )
    fulfillment_sync_days = fields.Integer(
        string="Fulfillment Synchronization Window (days)",
        default=7,
        help="Number of days before and after today for which the fulfillment "
        "of the operational planning is synchronized.",
    )
    fulfillment_last_update = fields.Datetime(
        readonly=True,
        help="Date of the last synchronization of the fulfillment. Only the "
        "operational orders modified since this date are read.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            rec.definition_id = rec.definition_id.create({})
        return records

    def _get_partner_delivery_duration(self, partner):
        self.ensure_one()
        return (
            partner.toursolver_delivery_duration
            if partner.toursolver_delivery_duration
            else self.delivery_duration
        )

    def _get_work_start_time(self):
        """
        Return the start time of the delivery to geo-optimize.

        The start time is now + the geo optimization duration
        """
        self.ensure_one()
        tz_name = self.env.context.get("tz") or self.env.user.tz
        if not tz_name:
            raise UserError(
                _("Please configure your timezone in your user preferences")
            )
        m, s = divmod(self.duration, 60)
        now = fields.Datetime.context_timestamp(self, datetime.now())
        return now + timedelta(minutes=m, seconds=s)

    def _get_work_start_time_formatted(self):
        return self._get_work_start_time().strftime("%H:%M:00")

    def _get_loading_duration_formatted(self):
        h, m = divmod(self.loading_duration, 60)
        return f"{h:02d}:{m:02d}:00"  # noqa: E231

    def _get_backend_default_options(self):
        return {"maxOptimDuration": seconds_to_duration(self.duration)}

    def _get_rqst_options_properties(self):
        self.ensure_one()
        result = self._get_backend_default_options()
        result.update(self._properties_to_dict(self.rqst_options_properties))
        return result

    def _get_advanced_settings(self):
        """Return the advanced settings to send to TourSolver"""
        self.ensure_one()
        lines = (self.advanced_settings or "").splitlines()
        return [line.strip() for line in lines if line.strip()]

    def _get_rqst_orders_properties(self):
        self.ensure_one()
        return self._properties_to_dict(self.rqst_orders_properties)

    def _properties_to_dict(self, properties):
        return {p.get("string"): p.get("value") for p in properties}

    # TourSolver API

    def _get_toursolver_url(self, action, **url_params):
        self.ensure_one()
        if not self.url or not self.api_key:
            raise ValidationError(_("The tousolver backend is not configured."))
        url_params = dict(url_params)
        url_params["tsCloudApiKey"] = self.api_key
        url_parts = list(urlparse(self.url))
        url_parts[2] = url_parts[2] + action
        url_parts[4] = urlencode(url_params)
        return urlunparse(url_parts)

    def _toursolver_call(self, http_method, action, params=None, payload=None):
        """Call the TourSolver web service and return its JSON response.

        :raise ToursolverTemporaryError: if the call may be retried later (the
            service throttles the calls, is unavailable or too slow).
        :raise ToursolverApiError: if the call fails or the service returns an
            error status.
        """
        self.ensure_one()
        params = {key: value for key, value in (params or {}).items() if value}
        url = self._get_toursolver_url(action, **params)
        try:
            response = requests.request(
                http_method,
                url,
                json=payload,
                headers={"Accept": "application/json"},
                timeout=(self.connection_timeout, self.read_timeout),
            )
            response.raise_for_status()
        except requests.HTTPError as http_error:
            raise self._get_http_error(http_method, action, http_error) from http_error
        except requests.RequestException as error:
            raise self._get_request_error(http_method, action, error) from error
        result = response.json()
        if result.get("status") == "ERROR":
            msg = result.get("message") or result.get("errCode") or _("Unknown error")
            _logger.error("TourSolver %s: %s", action, msg)
            raise ToursolverApiError(msg)
        return result

    def _get_http_error(self, http_method, action, http_error):
        """Return the exception to raise for an HTTP error response"""
        response = http_error.response
        msg = "\n".join(filter(None, [http_error.args[0], response.text]))
        # We log the headers to help to diagnose throttling or rate limit issues.
        hints = {
            key: value
            for key, value in response.headers.items()
            if "retry" in key.lower() or "limit" in key.lower()
        }
        if response.status_code in TEMPORARY_HTTP_ERRORS or (
            response.status_code in GATEWAY_HTTP_ERRORS
            and http_method in IDEMPOTENT_METHODS
        ):
            _logger.warning("TourSolver %s: temporary error %s %s", action, msg, hints)
            return ToursolverTemporaryError(
                msg, retry_after=self._get_retry_after(response)
            )
        _logger.error("TourSolver %s: %s %s", action, msg, hints)
        return ToursolverApiError(msg)

    def _get_request_error(self, http_method, action, error):
        """Return the exception to raise when no response is received"""
        msg = str(error)
        temporary = isinstance(error, (requests.ConnectionError, requests.Timeout))
        if (
            isinstance(error, requests.ReadTimeout)
            and http_method not in IDEMPOTENT_METHODS
        ):
            # The request has been sent: it may have been processed, retrying
            # it could e.g. launch the optimization twice.
            temporary = False
            msg = _(
                "%(error)s\nTourSolver didn't answer in time, the request may "
                "have been processed anyway.",
                error=msg,
            )
        if temporary:
            _logger.warning("TourSolver %s: temporary error %s", action, msg)
            return ToursolverTemporaryError(msg)
        _logger.error("TourSolver %s: %s", action, msg)
        return ToursolverApiError(msg)

    @api.model
    def _get_retry_after(self, response):
        """Return the delay in seconds given by the Retry-After header"""
        try:
            return max(int(response.headers["Retry-After"]), 0)
        except (KeyError, ValueError):
            return None

    def _api_optimize(self, optimize_request):
        """Launch an optimization. Return an ``OptimizeResult``."""
        return self._toursolver_call("POST", "optimize", payload=optimize_request)

    def _api_status(self, task_id):
        """Return the ``OptimStatusResult`` of an optimization task."""
        return self._toursolver_call("GET", "status", params={"taskId": task_id})

    def _api_stop(self, task_id):
        """Stop an optimization task. Return an ``OptimStopResult``."""
        return self._toursolver_call("POST", "stop", params={"taskId": task_id})

    def _api_tours_result(self, task_id):
        """Return the ``OptimToursResult`` of an optimization task."""
        return self._toursolver_call("GET", "toursResult", params={"taskId": task_id})

    def _api_add_visits(self, target_id, orders, language=None):
        """Add unplanned orders to a finished optimization.

        :param target_id: id of the simulation or of the optimization task
        :param orders: list of ``TSOrder``
        """
        payload = {"id": target_id, "orders": orders}
        if language:
            payload["language"] = language
        return self._toursolver_call("POST", "addVisits", payload=payload)

    def _api_export_to_operational_planning(self, export_request):
        """Export a finished optimization to the operational planning.

        :param export_request: an ``OperationalExportRequest``
        """
        return self._toursolver_call(
            "POST", "exportToOperationalPlanning", payload=export_request
        )

    def _api_fulfillment(
        self,
        start_date=None,
        end_date=None,
        last_update=None,
        user_login=None,
        zone_id=None,
    ):
        """Return the ``FulfillmentResult`` of the operational planning.

        Datetimes are naive UTC datetimes.
        """
        params = {
            "startDate": start_date and start_date.strftime(API_DATETIME_FORMAT),
            "endDate": end_date and end_date.strftime(API_DATETIME_FORMAT),
            "lastUpdate": last_update and last_update.strftime(API_DATETIME_FORMAT),
            "userLogin": user_login,
            "zoneId": zone_id or ("UTC" if start_date or end_date else None),
        }
        return self._toursolver_call("GET", "fulfillment", params=params)

    # Fulfillment synchronization

    @api.model
    def _cron_sync_fulfillment(self):
        for backend in self.search([]):
            try:
                with self.env.cr.savepoint():
                    backend._sync_fulfillment()
            except ToursolverApiError as error:
                _logger.error(
                    "Fulfillment synchronization failed for %s: %s",
                    backend.name,
                    error.args[0],
                )

    def _sync_fulfillment(self):
        self.ensure_one()
        now = fields.Datetime.now()
        window = timedelta(days=self.fulfillment_sync_days)
        result = self._api_fulfillment(
            start_date=now - window,
            end_date=now + window,
            last_update=self.fulfillment_last_update,
        )
        self.env["toursolver.visit"]._update_fulfillment(
            self, result.get("operationalOrderAchievements") or []
        )
        self.fulfillment_last_update = now
