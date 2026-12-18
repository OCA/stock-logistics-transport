# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import datetime, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .tools import ToursolverOrder, duration_to_hours

# Values of TSPlanned.stopType
STOP_TYPE_VISIT = 0
STOP_TYPE_START = 1
STOP_TYPE_END = 2


class ToursolverSimulation(models.Model):
    """A TourSolver simulation: the planning produced by an optimization.

    The simulation lives in TourSolver where users can still modify it. In Odoo
    it holds the tours (one per resource and per day) and their visits as they
    were last read from the ``toursResult`` service.
    """

    _name = "toursolver.simulation"
    _description = "TourSolver Simulation"
    _order = "begin_date desc, id desc"

    name = fields.Char(required=True, readonly=True)
    backend_id = fields.Many2one(
        comodel_name="toursolver.backend",
        string="TourSolver Backend",
        required=True,
        readonly=True,
        ondelete="restrict",
    )
    toursolver_id = fields.Char(
        string="TourSolver Simulation ID",
        readonly=True,
        index=True,
        copy=False,
        help="Identifier of the simulation in TourSolver (simulationId).",
    )
    begin_date = fields.Date(
        required=True,
        readonly=True,
        help="Real date corresponding to the day 1 of the simulation.",
    )
    task_ids = fields.One2many(
        comodel_name="toursolver.task",
        inverse_name="simulation_id",
        string="Optimization Tasks",
        readonly=True,
    )
    tour_ids = fields.One2many(
        comodel_name="toursolver.tour",
        inverse_name="simulation_id",
        string="Tours",
        readonly=True,
    )
    visit_ids = fields.One2many(
        comodel_name="toursolver.visit",
        inverse_name="simulation_id",
        string="Visits",
        readonly=True,
    )
    shipment_advice_ids = fields.Many2many(
        comodel_name="shipment.advice",
        compute="_compute_shipment_advice_ids",
    )
    tour_count = fields.Integer(compute="_compute_stats")
    visit_count = fields.Integer(compute="_compute_stats")
    total_cost = fields.Float(compute="_compute_stats")
    total_distance = fields.Float(
        compute="_compute_stats", help="Total travel distance (km)"
    )

    _sql_constraints = [
        (
            "toursolver_id_uniq",
            "unique(backend_id, toursolver_id)",
            "A TourSolver simulation can only be registered once per backend.",
        )
    ]

    @api.depends("tour_ids.shipment_advice_ids")
    def _compute_shipment_advice_ids(self):
        for rec in self:
            rec.shipment_advice_ids = rec.tour_ids.shipment_advice_ids

    @api.depends("tour_ids.total_cost", "tour_ids.travel_distance", "visit_ids")
    def _compute_stats(self):
        for rec in self:
            rec.tour_count = len(rec.tour_ids)
            rec.visit_count = len(rec.visit_ids)
            rec.total_cost = sum(rec.tour_ids.mapped("total_cost"))
            rec.total_distance = sum(rec.tour_ids.mapped("travel_distance"))

    def action_view_tours(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Tours"),
            "res_model": "toursolver.tour",
            "view_mode": "tree,form",
            "domain": [("simulation_id", "=", self.id)],
        }

    def action_view_shipment_advices(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Shipment Advices"),
            "res_model": "shipment.advice",
            "view_mode": "tree,form",
            "domain": [("id", "in", self.shipment_advice_ids.ids)],
        }

    # Import of the TourSolver result

    def _import_tours_result(self, result, orders, resources):
        """Create or update tours and visits from an ``OptimToursResult``.

        The import is idempotent: tours are matched by resource and day, visits
        by stop id, so the same result (or a version of the simulation modified
        in TourSolver) can be imported again. Tours and visits no longer present
        in the result are removed.

        :param result: the ``OptimToursResult`` payload (dict)
        :param orders: the :class:`ToursolverOrder` sent to TourSolver, by
            order id
        :param resources: ``toursolver.resource`` records used for the
            optimization
        """
        self.ensure_one()
        tour_model = self.env["toursolver.tour"]
        visit_model = self.env["toursolver.visit"]
        tours_by_key = {
            (tour.resource_ref, tour.day_id): tour for tour in self.tour_ids
        }
        visits_by_stop_id = {visit.stop_id: visit for visit in self.visit_ids}
        imported_tours = tour_model.browse()
        imported_visits = visit_model.browse()
        for sequence, tour_data in enumerate(result.get("tours") or [], start=1):
            tour_vals = self._prepare_tour_vals(tour_data, resources, sequence)
            key = (tour_vals["resource_ref"], tour_vals["day_id"])
            tour = tours_by_key.get(key)
            if tour:
                tour.write(tour_vals)
            else:
                tour = tour_model.create(tour_vals)
            imported_tours |= tour
            for rank, stop_data in enumerate(self._get_visit_stops(tour_data), 1):
                visit_vals = self._prepare_visit_vals(tour, stop_data, rank, orders)
                visit = visits_by_stop_id.get(visit_vals["stop_id"])
                if visit:
                    visit.write(visit_vals)
                else:
                    visit = visit_model.create(visit_vals)
                imported_visits |= visit
        (self.visit_ids - imported_visits).unlink()
        (self.tour_ids - imported_tours).unlink()
        return imported_tours

    @api.model
    def _get_visit_stops(self, tour_data):
        return [
            stop
            for stop in tour_data.get("plannedOrders") or []
            if stop.get("stopId")
            and stop.get("stopType", STOP_TYPE_VISIT) == STOP_TYPE_VISIT
        ]

    def _prepare_tour_vals(self, tour_data, resources, sequence):
        self.ensure_one()
        planned_orders = tour_data.get("plannedOrders") or []
        resource_ref = tour_data.get("resourceId") or next(
            (stop["resourceId"] for stop in planned_orders if stop.get("resourceId")),
            None,
        )
        start_dt = end_dt = False
        for stop in planned_orders:
            stop_type = stop.get("stopType")
            if stop_type == STOP_TYPE_START:
                start_dt = self._time_to_datetime(
                    stop.get("stopStartTime"), stop.get("dayId")
                )
            elif stop_type == STOP_TYPE_END:
                end_dt = self._time_to_datetime(
                    stop.get("stopStartTime"), stop.get("dayId")
                )
        return {
            "simulation_id": self.id,
            "sequence": sequence,
            "resource_ref": resource_ref,
            "toursolver_resource_id": resources.filtered(
                lambda r: r.resource_id == resource_ref
            )[:1].id,
            "day_id": tour_data.get("dayId") or "1",
            "mobile_login": tour_data.get("mobileLogin"),
            "delivery_cost": tour_data.get("deliveryCost") or 0.0,
            "additional_cost": tour_data.get("additionalCost") or 0.0,
            "total_cost": tour_data.get("totalCost") or 0.0,
            # travelDistance is expressed in meters
            "travel_distance": (tour_data.get("travelDistance") or 0) / 1000,
            "travel_duration": duration_to_hours(tour_data.get("travelDuration")),
            "start_datetime": start_dt,
            "end_datetime": end_dt,
        }

    def _prepare_visit_vals(self, tour, stop_data, rank, orders):
        self.ensure_one()
        stop_id = str(stop_data["stopId"])
        # TODO what to do if the stop_id is not found in orders?
        # At this point, if the stop_id is not found in orders,
        # we default to empty partner, operation type and picking set.
        order = orders.get(stop_id) or ToursolverOrder(
            stop_id, self.env["res.partner"], False, self.env["stock.picking"]
        )
        return {
            "tour_id": tour.id,
            "stop_id": stop_id,
            "sequence": rank,
            "stop_position": stop_data.get("stopPosition"),
            "partner_id": order.partner.id,
            "operation_type": order.operation_type,
            "picking_ids": [fields.Command.set(order.pickings.ids)],
            "planned_datetime": self._time_to_datetime(
                stop_data.get("stopStartTime"), stop_data.get("dayId")
            ),
            "stop_duration": duration_to_hours(stop_data.get("stopDuration")),
            "stop_status": stop_data.get("stopStatus"),
        }

    def _time_to_datetime(self, start_time, day_id):
        """Convert a TourSolver time on a given day into a naive UTC datetime.

        TourSolver times are local times relative to the day 1 of the simulation.
        """
        self.ensure_one()
        if not start_time:
            return False
        fmt = "%H:%M:%S" if start_time.count(":") == 2 else "%H:%M"
        time_obj = datetime.strptime(start_time, fmt)
        tz_name = self.env.context.get("tz") or self.env.user.tz
        if not tz_name:
            raise UserError(
                _("Please configure your timezone in your user preferences")
            )
        local_tz = pytz.timezone(tz_name)
        local_dt = datetime.combine(self.begin_date, time_obj.time())
        local_dt += timedelta(days=int(day_id or 1) - 1)
        local_dt = local_tz.localize(local_dt)
        return local_dt.astimezone(pytz.utc).replace(tzinfo=None)
