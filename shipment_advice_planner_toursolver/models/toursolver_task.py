# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import json
import logging
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..exceptions import ToursolverApiError, ToursolverTemporaryError
from .tools import ToursolverOrder, seconds_to_duration

_logger = logging.getLogger("TourSolver Connexion")

# TourSolver operation of the pickings, by picking type code
OPERATION_TYPES = {"outgoing": "delivery", "incoming": "pickup"}
OPTIMIZATION_LATENCY_MARGIN = 5


class ToursolverTask(models.Model):
    """An optimization job submitted to TourSolver.

    The life of a task:

    1. the optimization request is sent to TourSolver (``optimize``);
    2. its status is checked until the optimization is terminated (``status``);
    3. its result is fetched (``toursResult``) or pushed by TourSolver to a
       webhook, then applied: the tours and visits of the simulation are
       imported and the shipment advices planned accordingly;
    4. the simulation can be modified into the TourSolver UI then resynchronized:
       the result is applied again.
    """

    _name = "toursolver.task"
    _description = "Toursolver Task"

    name = fields.Char(readonly=True)
    picking_ids = fields.One2many(
        comodel_name="stock.picking",
        string="Pickings",
        readonly=True,
        inverse_name="toursolver_task_id",
    )
    date = fields.Date(readonly=True, default=fields.Date.context_today)
    task_id = fields.Char(
        "Toursolver task id",
        help="Identifier of the task submitted to the TourSolver service to "
        "optimize the planning/path.",
        readonly=True,
    )
    submission_date = fields.Datetime(
        readonly=True,
        copy=False,
        help="When the optimization request has been accepted by TourSolver.",
    )
    toursolver_status = fields.Char(
        "TourSolver status",
        help="Status of the optimization task provided by the TourSolver service.",
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("in_progress", "In progress"),
            ("aborted", "Aborted"),
            ("error", "Error"),
            ("success", "Success"),
            ("done", "Done"),
            ("cancelled", "Cancelled"),
        ],
        readonly=True,
        store=True,
        compute="_compute_state",
    )
    toursolver_error_message = fields.Text(readonly=True)
    warehouse_id = fields.Many2one(comodel_name="stock.warehouse", readonly=True)
    dock_id = fields.Many2one(comodel_name="stock.dock", readonly=True)
    toursolver_backend_id = fields.Many2one(
        comodel_name="toursolver.backend",
        string="TourSolver Backend",
        readonly=True,
    )
    delivery_resource_ids = fields.Many2many(
        comodel_name="toursolver.resource", string="Delivery resources", readonly=True
    )
    result_data = fields.Binary(attachment=True, readonly=True)
    result_data_filename = fields.Char(readonly=True)
    result_json = fields.Json(compute="_compute_result_json")
    request_data = fields.Binary(readonly=True)
    request_data_filename = fields.Char(readonly=True)
    simulation_id = fields.Many2one(
        comodel_name="toursolver.simulation",
        string="Simulation",
        readonly=True,
        copy=False,
        help="Simulation produced by this optimization task.",
    )
    shipment_advice_ids = fields.One2many(
        comodel_name="shipment.advice",
        inverse_name="toursolver_task_id",
        string="Shipment Advices",
        readonly=True,
    )
    operational_planning_export_date = fields.Datetime(
        readonly=True,
        copy=False,
        help="Date of the last export of the optimization to the operational "
        "planning (mobile app).",
    )
    force_delivery_first = fields.Boolean(
        help="Force the delivery to be planned first before other operations. "
        "If set and the shipment contains pickups and deliveries, this "
        "ensures that the deliveries operations are the first ones to be "
        "processed in the resulting plan and other operations follow afterwards.",
        default=False,
    )

    @api.depends("result_data")
    def _compute_result_json(self):
        for record in self:
            val = {}
            if record.result_data:
                val = json.loads(base64.b64decode(record.result_data))
            record.result_json = val

    @api.model_create_multi
    def create(self, vals_list):
        sequence_model = self.env["ir.sequence"]
        for vals in vals_list:
            name = sequence_model.next_by_code("toursolver.task")
            if vals.get("name"):
                name = f"{name} {vals.get('name')}"
            vals["name"] = name
        return super().create(vals_list)

    @api.depends("toursolver_status")
    def _compute_state(self):
        for record in self:
            status = record.toursolver_status
            status = status and status.lower()
            if not status:
                state = "draft"
            elif status in ("error", "failed"):
                state = "error"
            elif status == "aborted":
                state = "cancelled"
            elif status == "terminated":
                state = "success"
            elif status == "done":
                state = "done"
            else:
                state = "in_progress"
            record.state = state

    @api.model
    def _get_default_toursolver_backend(self):
        # IDEA Does it make sense to have a default
        # backend at the company level? Would it be more
        # accurate to have it at the warehouse level instead?
        user_company = self.env.company
        if (
            not user_company.toursolver_backend_id
            or not user_company.toursolver_backend_id.active
        ):
            raise ValidationError(_("There is no active backend for TourSolver."))
        return user_company.toursolver_backend_id

    # Actions

    def button_send_request(self):
        for rec in self:
            rec._send_optimization_request()

    def button_check_status(self):
        for rec in self:
            rec._check_optimization_status()

    def button_fetch_result(self):
        for rec in self:
            rec._fetch_optimization_result()

    def button_resync_simulation(self):
        for rec in self:
            rec._resync_simulation()

    def button_export_to_operational_planning(self):
        for rec in self:
            rec._export_to_operational_planning()

    def button_cancel(self):
        self.write({"toursolver_status": "aborted"})

    def button_show_shipment_advice(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Shipment Advice"),
            "view_mode": "calendar,tree,form",
            "res_model": self.shipment_advice_ids._name,
            "domain": [("toursolver_task_id", "=", self.id)],
            "context": self.env.context,
        }

    @api.model
    def _cron_sync_task(self):
        for task in self.search([("state", "=", "in_progress")]):
            task._check_optimization_status()
        for task in self.search([("state", "=", "success")]):
            task._fetch_optimization_result()
        for task in self.search([("state", "=", "draft")]):
            task._send_optimization_request()

    # State transitions: the only methods writing the TourSolver status

    def _mark_submitted(self, task_ref, status):
        self.write(
            {
                "task_id": task_ref,
                "submission_date": fields.Datetime.now(),
                "toursolver_status": status,
                "toursolver_error_message": False,
            }
        )

    def _get_optimization_time(self):
        """Return the number of seconds TourSolver takes to optimize.

        TourSolver optimizes for the duration configured on the backend
        (``maxOptimDuration``), a margin accounts for the network latency.
        Return 0 if the duration is left to TourSolver.
        """
        self.ensure_one()
        duration = self.toursolver_backend_id.duration
        return duration + OPTIMIZATION_LATENCY_MARGIN if duration else 0

    def _get_remaining_optimization_time(self):
        """Return the number of seconds before the end of the optimization:
        checking the status before is useless."""
        self.ensure_one()
        if not self.submission_date:
            return 0
        end = self.submission_date + timedelta(seconds=self._get_optimization_time())
        return max((end - fields.Datetime.now()).total_seconds(), 0)

    def _update_optimization_status(self, optimize_status, message=None):
        self.toursolver_status = optimize_status
        if self.state == "error":
            if message:
                self.toursolver_error_message = message
        else:
            # forget a temporary error of a previous call
            self.toursolver_error_message = False

    def _mark_terminated(self):
        self.toursolver_status = "terminated"

    def _mark_done(self):
        self.write({"toursolver_status": "done", "toursolver_error_message": False})

    def _mark_failed(self, message):
        self.write({"toursolver_status": "error", "toursolver_error_message": message})

    def _on_temporary_error(self, error):
        """A call to TourSolver failed but may succeed later.

        The task keeps its state, so that the call is retried by the next
        synchronization; the error is only reported.
        """
        self.toursolver_error_message = str(error.args[0])

    def _is_result_pushed(self):
        """Whether TourSolver pushes the result once the optimization ends.

        By default the result is polled: the status is checked until the
        optimization is terminated, then the result is fetched. Override it
        when the result is delivered otherwise (e.g. to a webhook): the status
        is then only checked as a fallback.
        """
        self.ensure_one()
        return False

    def _is_result_applied(self):
        """Whether the shipment advices are already planned from a result.

        A result received afterwards is a resynchronization of the simulation.
        """
        return self.state == "done"

    # 1. Send the optimization request

    def _send_optimization_request(self):
        self.ensure_one()
        if self.task_id:
            return
        request = self._prepare_optimize_request()
        self._store_request(request)
        try:
            response = self.toursolver_backend_id._api_optimize(request)
        except ToursolverTemporaryError as error:
            self._on_temporary_error(error)
            return
        except ToursolverApiError as error:
            self._mark_failed(str(error.args[0]))
            return
        self._mark_submitted(response.get("taskId"), response.get("status"))

    def _store_request(self, request):
        self.write(
            {
                "request_data": base64.b64encode(json.dumps(request).encode()),
                "request_data_filename": f"{self.name} request data.json",
            }
        )

    def _prepare_optimize_request(self):
        """Return the ``OptimizeRequest`` of the task"""
        self.ensure_one()
        request = self._prepare_request_simulation()
        request.update(
            {
                "depots": self._prepare_request_depots(),
                "orders": self._prepare_request_orders(),
                "resources": self._prepare_request_resources(),
                "options": self._prepare_request_options(),
            }
        )
        return request

    def _prepare_request_simulation(self):
        data = {
            "simulationName": self.name,
            "countryCode": self.env.company.country_id.code,
            "beginDate": self._format_date(self.date),
            "language": self.env.user.lang,
        }
        if self.toursolver_backend_id.organization:
            data["organization"] = self.toursolver_backend_id.organization
        return data

    @api.model
    def _format_date(self, date):
        return date.strftime("%Y-%m-%d")

    def _prepare_request_depots(self):
        address = self.warehouse_id.partner_id
        return [
            {
                "x": address.partner_longitude,
                "y": address.partner_latitude,
                "id": f"dep_{address.id}",
            }
        ]

    def _prepare_request_orders(self):
        return [self._prepare_request_order(order) for order in self._get_orders()]

    def _prepare_request_order(self, order):
        """Return the ``TSOrder`` of a :class:`ToursolverOrder`"""
        self.ensure_one()
        backend = self.toursolver_backend_id
        partner = order.partner
        phones = filter(None, (partner.mobile or None, partner.phone or None))
        data = {
            "customerId": partner.ref,
            "fixedVisitDuration": seconds_to_duration(
                backend._get_partner_delivery_duration(partner)
            ),
            "label": partner.display_name,
            "phone": "| ".join(phones),
            "x": partner.partner_longitude,
            "y": partner.partner_latitude,
            "possibleVisitDays": ["1"],
        }
        data.update(backend._get_rqst_orders_properties())
        # the order properties of the backend can't override the identity of the
        # order
        data.update({"id": order.id, "type": self._get_request_order_type(order)})
        data["customDataMap"] = self._prepare_request_order_custom_data(order)
        if not backend.delivery_window_disabled:
            time_windows = self._prepare_request_order_time_windows(partner)
            if time_windows:
                data["timeWindows"] = time_windows
        return data

    def _get_request_order_type(self, order):
        """Return the TourSolver order type: 0 delivery, 1 pickup, 2 delivery
        planned before the pickups"""
        if order.operation_type == "pickup":
            return 1
        if self.force_delivery_first:
            return 2
        return 0

    @api.model
    def _prepare_request_order_custom_data(self, order):
        partner = order.partner
        custom_data = {"pickingIds": json.dumps(order.pickings.ids)}
        if partner.comment:
            custom_data["notes"] = partner.comment
        if partner.contact_address.strip():
            custom_data["address"] = partner.contact_address
        return custom_data

    def _prepare_request_order_time_windows(self, partner):
        delivery_windows = partner._get_delivery_windows(
            str(fields.Date.from_string(self.date).weekday())
        )
        if not delivery_windows:
            default_time_window = self._get_default_time_window()
            return [default_time_window] if default_time_window else []
        return [
            {
                "beginTime": window.float_to_time_repr(window.time_window_start),
                "endTime": window.float_to_time_repr(window.time_window_end),
            }
            for window in delivery_windows
        ]

    def _get_default_time_window(self):
        self.ensure_one()
        delivery_window_model = self.env["toursolver.delivery.window"]
        backend = self.toursolver_backend_id
        if (
            not backend.partner_default_delivery_window_start
            or not backend.partner_default_delivery_window_end
        ):
            return None
        return {
            "beginTime": delivery_window_model.float_to_time_repr(
                backend.partner_default_delivery_window_start
            ),
            "endTime": delivery_window_model.float_to_time_repr(
                backend.partner_default_delivery_window_end
            ),
        }

    def _prepare_request_resources(self):
        return [
            self._prepare_request_resource(resource)
            for resource in self.delivery_resource_ids
        ]

    def _prepare_request_resource(self, resource):
        data = resource._get_resource_properties()
        data.update(self._prepare_request_resource_positions(resource))
        return data

    def _prepare_request_resource_positions(self, resource):
        """Start and end at the warehouse, or end at the delivery person"""
        start = end = self.warehouse_id.partner_id
        if resource.use_delivery_person_coordinates_as_end and resource.partner_id:
            end = resource.partner_id
        return {
            "startX": start.partner_longitude,
            "startY": start.partner_latitude,
            "endX": end.partner_longitude,
            "endY": end.partner_latitude,
        }

    def _prepare_request_options(self):
        self.ensure_one()
        backend = self.toursolver_backend_id
        options = backend._get_rqst_options_properties()
        options["maxOptimDuration"] = seconds_to_duration(backend.duration)
        advanced_settings = backend._get_advanced_settings()
        if advanced_settings:
            options["advancedSettings"] = advanced_settings
        return options

    # Orders: the link between the pickings and the TourSolver visits

    def _get_orders(self, pickings=None):
        """Group pickings into TourSolver orders, by partner and operation.

        :param pickings: the pickings to group, the pickings of the task by default
        :return: list of :class:`ToursolverOrder`
        """
        self.ensure_one()
        if pickings is None:
            pickings = self.picking_ids
        pickings_by_order = defaultdict(lambda: self.env["stock.picking"])
        for picking in pickings.filtered("partner_id"):
            operation_type = self._get_operation_type(picking)
            pickings_by_order[(picking.partner_id, operation_type)] |= picking
        return [
            ToursolverOrder(
                self._get_order_id(partner, operation_type),
                partner,
                operation_type,
                order_pickings,
            )
            for (partner, operation_type), order_pickings in pickings_by_order.items()
        ]

    @api.model
    def _get_operation_type(self, picking):
        operation_type = OPERATION_TYPES.get(picking.picking_type_id.code)
        if not operation_type:
            raise ValidationError(
                _(
                    "Picking %(picking)s has an unsupported operation type "
                    "%(operation_type)s for TourSolver.",
                    picking=picking.display_name,
                    operation_type=picking.picking_type_id.code,
                )
            )
        return operation_type

    @api.model
    def _get_order_id(self, partner, operation_type):
        return f"{partner.id}_{operation_type}"

    def _get_expected_orders(self):
        """Return the orders a result must visit, by order id.

        Once the shipment advices are planned, the pickings removed from them
        are no longer expected: their visits must be removed into TourSolver.
        """
        self.ensure_one()
        pickings = self.picking_ids
        if self._is_result_applied() and self.shipment_advice_ids:
            pickings &= self.shipment_advice_ids.planned_picking_ids
        return {order.id: order for order in self._get_orders(pickings)}

    # 2. Follow the optimization

    def _check_optimization_status(self):
        self.ensure_one()
        if self.state != "in_progress":
            # The result may have been pushed by TourSolver in the meantime
            return
        try:
            status = self.toursolver_backend_id._api_status(self.task_id)
        except ToursolverTemporaryError as error:
            self._on_temporary_error(error)
            return
        except ToursolverApiError as error:
            self._mark_failed(str(error.args[0]))
            return
        if not status:
            return
        self._update_optimization_status(
            status["optimizeStatus"], message=status.get("message")
        )
        if status.get("simulationId"):
            # simulations are only readable by stock users
            self.sudo()._get_or_create_simulation(status["simulationId"])

    def _fetch_optimization_result(self):
        """Fetch then apply the result of a terminated optimization.

        Nothing is done if the result has already been applied, for instance
        when TourSolver pushed it to a webhook.
        """
        self.ensure_one()
        if self.state != "success":
            return
        try:
            result = self.toursolver_backend_id._api_tours_result(self.task_id)
        except ToursolverTemporaryError as error:
            self._on_temporary_error(error)
            return
        except ToursolverApiError as error:
            self._mark_failed(str(error.args[0]))
            return
        self._apply_optimization_result(result)

    def _resync_simulation(self):
        """Apply the changes made to the simulation into the TourSolver UI."""
        self.ensure_one()
        if not self._is_result_applied():
            raise UserError(
                _(
                    "The TourSolver task %(task)s can't be synchronized since "
                    "its result has not been processed yet.",
                    task=self.name,
                )
            )
        # An error is raised to the user: the shipment advices planned from
        # the previous result remain valid.
        result = self.toursolver_backend_id._api_tours_result(self.task_id)
        self._apply_optimization_result(result)

    # 3. Apply a result

    def _apply_optimization_result(self, result):
        """Apply an ``OptimToursResult`` received from TourSolver.

        The result is either fetched from the ``toursResult`` service or pushed
        by TourSolver to a webhook. It's applied again to resynchronize a
        simulation modified into TourSolver.
        """
        self.ensure_one()
        if self.state == "in_progress":
            # The result has been pushed before the status was checked
            self._mark_terminated()
        if self.state not in ("success", "done"):
            return
        errors = self._check_result_consistency(result)
        if errors:
            self._reject_result(result, errors)
            return
        self._store_result(result)
        # simulations are only readable by stock users
        simulation = self.sudo()._get_or_create_simulation(
            result.get("simulationId") or self._get_simulation_ref()
        )
        tours = simulation._import_tours_result(
            result, self._get_expected_orders(), self.delivery_resource_ids
        ).with_env(self.env)
        self._plan_shipment_advices(tours)
        self._mark_done()

    def _get_simulation_ref(self):
        """Return the TourSolver id of the simulation of the task.

        The ``toursResult`` service doesn't give it, only the status does. It
        is needed to match the fulfillment of the visits, so the status is
        read if the result is received before the status has been checked
        (e.g. pushed to a webhook).
        """
        self.ensure_one()
        if self.simulation_id.toursolver_id:
            return self.simulation_id.toursolver_id
        try:
            status = self.toursolver_backend_id._api_status(self.task_id)
        except ToursolverApiError as error:
            _logger.warning(
                "The simulation of the TourSolver task %s is unknown: %s",
                self.task_id,
                error.args[0],
            )
            return None
        return status.get("simulationId")

    def _check_result_consistency(self, result):
        """Return the differences between the orders expected by Odoo and the
        orders visited by the result.

        Every expected order must be visited by a tour and every visit must
        correspond to an expected order.
        """
        self.ensure_one()
        expected_orders = self._get_expected_orders()
        visited_order_ids = self._get_visited_order_ids(result)
        missing_order_ids = set(expected_orders) - visited_order_ids
        if self._is_result_applied():
            # orders sent with addVisits are not yet planned into the TourSolver UI
            missing_order_ids -= self._get_unplanned_order_ids(result)
        unexpected_order_ids = visited_order_ids - set(expected_orders)
        errors = []
        if missing_order_ids:
            operations = ", ".join(
                _(
                    "%(partner)s (%(operation)s)",
                    partner=expected_orders[order_id].partner.display_name,
                    operation=expected_orders[order_id].operation_type,
                )
                for order_id in sorted(missing_order_ids)
            )
            errors.append(
                _(
                    "The following operations are not found into the "
                    "optimization result: %(operations)s",
                    operations=operations,
                )
            )
        if unexpected_order_ids:
            errors.append(
                _(
                    "The following order ids are not expected into the "
                    "optimization result: %(names)s",
                    names=", ".join(sorted(unexpected_order_ids)),
                )
            )
        return errors

    @api.model
    def _get_visited_order_ids(self, result):
        return {
            str(stop["stopId"])
            for tour in result.get("tours") or []
            for stop in self.env["toursolver.simulation"]._get_visit_stops(tour)
            if stop.get("resourceId", tour.get("resourceId"))
        }

    @api.model
    def _get_unplanned_order_ids(self, result):
        return {
            str(order.get("stopID") or order.get("stopId"))
            for order in result.get("unplannedOrders") or []
        }

    def _reject_result(self, result, errors):
        """An inconsistent result fails the optimization. A modified simulation
        is rejected: the shipment advices stay planned as they are."""
        if self._is_result_applied():
            rejection = _(
                "The simulation received from TourSolver has been rejected "
                "since it doesn't match the shipment advices."
            )
            self.toursolver_error_message = "\n".join([rejection] + errors)
            return
        self._store_result(result)
        self._mark_failed("\n".join(errors))

    def _store_result(self, result):
        self.ensure_one()
        self.write(
            {
                "result_data": base64.b64encode(json.dumps(result).encode()),
                "result_data_filename": f"{self.name} result data.json",
            }
        )

    def _get_or_create_simulation(self, toursolver_simulation_id=None):
        """Return the simulation of the task, creating it if needed."""
        self.ensure_one()
        simulation = self.simulation_id
        if not simulation and toursolver_simulation_id:
            # a simulation can be optimized again into TourSolver
            simulation = simulation.search(
                [
                    ("backend_id", "=", self.toursolver_backend_id.id),
                    ("toursolver_id", "=", toursolver_simulation_id),
                ],
                limit=1,
            )
        if not simulation:
            simulation = self.env["toursolver.simulation"].create(
                self._prepare_simulation_vals(toursolver_simulation_id)
            )
        if not self.simulation_id:
            self.simulation_id = simulation
        elif toursolver_simulation_id and not simulation.toursolver_id:
            simulation.toursolver_id = toursolver_simulation_id
        return simulation

    def _prepare_simulation_vals(self, toursolver_simulation_id):
        self.ensure_one()
        return {
            "name": self.name,
            "backend_id": self.toursolver_backend_id.id,
            "toursolver_id": toursolver_simulation_id,
            "begin_date": self.date,
        }

    def _plan_shipment_advices(self, tours):
        """Plan a shipment advice for each tour, sorted as the tour visits.

        When the task optimizes existing shipment advices, these are linked to
        the tour of their resource. Otherwise, one shipment advice is created per
        tour visiting pickings.
        """
        self.ensure_one()
        if self.shipment_advice_ids:
            self._link_shipment_advices_to_tours(tours)
        else:
            for tour in tours.filtered("visit_ids.picking_ids"):
                self._create_shipment_advice(tour)
        self.shipment_advice_ids._toursolver_apply_tour_sequence()

    def _link_shipment_advices_to_tours(self, tours):
        self.ensure_one()
        for shipment in self.shipment_advice_ids:
            tour = tours.filtered(
                lambda t, r=shipment.toursolver_resource_id: t.toursolver_resource_id
                == r
            )[:1]
            if not tour and len(tours) == 1 and len(self.shipment_advice_ids) == 1:
                tour = tours
            shipment.toursolver_tour_id = tour

    def _create_shipment_advice(self, tour):
        self._new_shipment_advice_planner(tour)._plan_shipments_for_method()

    def _new_shipment_advice_planner(self, tour):
        """Return the planner of the shipment advice of a tour"""
        planner = self.env["shipment.advice.planner"].new({})
        planner.warehouse_id = self.warehouse_id
        planner.shipment_planning_method = "simple"
        planner.picking_to_plan_ids = tour.visit_ids.picking_ids
        planner.toursolver_resource_id = tour.toursolver_resource_id
        planner.toursolver_task_id = self
        planner.toursolver_tour_id = tour
        planner.dock_id = self.dock_id
        return planner

    # 4. Export to the operational planning (mobile app)

    def _export_to_operational_planning(self):
        """Make the tours available to the resources into the TourSolver mobile
        app."""
        self.ensure_one()
        if not self._is_result_applied() or not self.simulation_id.tour_ids:
            raise UserError(
                _(
                    "Only a completed optimization can be exported to the "
                    "operational planning (%(task)s).",
                    task=self.display_name,
                )
            )
        self.toursolver_backend_id._api_export_to_operational_planning(
            self._prepare_operational_planning_export_request()
        )
        self.operational_planning_export_date = fields.Datetime.now()

    def _prepare_operational_planning_export_request(self):
        """Return the ``OperationalExportRequest`` of the task"""
        self.ensure_one()
        tours = self.simulation_id.tour_ids
        return {
            "taskId": self.task_id,
            "startDate": self._format_date(self.simulation_id.begin_date),
            "dayNums": sorted({int(tour.day_id or 1) for tour in tours}),
            "resourceMapping": [
                self._prepare_operational_resource_mapping(tour) for tour in tours
            ],
            "force": self.toursolver_backend_id.operational_planning_force_export,
            "zoneId": self._get_zone_id(),
        }

    def _get_zone_id(self):
        """Return the time zone of the tours.

        It's the time zone of the warehouse, then of its company: the export
        is often made by a job or a scheduled action, whose user has no time
        zone. The time zone of the user is only a fallback.
        """
        self.ensure_one()
        company = self.warehouse_id.company_id or self.env.company
        return (
            self.warehouse_id.partner_id.tz
            or company.partner_id.tz
            or self.env.context.get("tz")
            or self.env.user.tz
            or "UTC"
        )

    @api.model
    def _prepare_operational_resource_mapping(self, tour):
        operational_id = tour._get_operational_id()
        if not operational_id:
            raise UserError(
                _(
                    "No mobile login is defined for the resource %(resource)s.",
                    resource=tour.toursolver_resource_id.display_name
                    or tour.resource_ref,
                )
            )
        return {
            "id": tour.resource_ref,
            "operationalId": operational_id,
            "day": int(tour.day_id or 1),
        }
