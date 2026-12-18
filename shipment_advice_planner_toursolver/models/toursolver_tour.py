# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import _, api, fields, models


class ToursolverTour(models.Model):
    """A tour of a TourSolver simulation (TSTour).

    TourSolver returns one tour per resource and per day. A tour is executed
    through a shipment advice.
    """

    _name = "toursolver.tour"
    _description = "TourSolver Tour"
    _order = "simulation_id desc, sequence, id"

    name = fields.Char(compute="_compute_name")
    simulation_id = fields.Many2one(
        comodel_name="toursolver.simulation",
        required=True,
        readonly=True,
        index=True,
        ondelete="cascade",
    )
    sequence = fields.Integer(readonly=True)
    resource_ref = fields.Char(
        string="Resource ID",
        required=True,
        readonly=True,
        help="Identifier of the resource in TourSolver (resourceId).",
    )
    toursolver_resource_id = fields.Many2one(
        comodel_name="toursolver.resource",
        string="TourSolver Resource",
        readonly=True,
    )
    day_id = fields.Char(string="Day", readonly=True, default="1")
    mobile_login = fields.Char(readonly=True)
    shipment_advice_ids = fields.One2many(
        comodel_name="shipment.advice",
        inverse_name="toursolver_tour_id",
        string="Shipment Advices",
        readonly=True,
    )
    visit_ids = fields.One2many(
        comodel_name="toursolver.visit",
        inverse_name="tour_id",
        string="Visits",
        readonly=True,
    )
    visit_count = fields.Integer(compute="_compute_visit_count", store=True)
    delivery_cost = fields.Float(readonly=True)
    additional_cost = fields.Float(readonly=True)
    total_cost = fields.Float(readonly=True)
    travel_distance = fields.Float(readonly=True, help="Travel distance (km)")
    travel_duration = fields.Float(
        readonly=True,
        help="Driving time (hours), excluding the time spent at each stop",
    )
    start_datetime = fields.Datetime(readonly=True)
    end_datetime = fields.Datetime(readonly=True)
    total_time = fields.Float(
        compute="_compute_total_time",
        store=True,
        help="Total time of the tour (hours), including the time spent at each "
        "stop and the reloading time",
    )

    _sql_constraints = [
        (
            "resource_day_uniq",
            "unique(simulation_id, resource_ref, day_id)",
            "A simulation can only contain one tour per resource and per day.",
        )
    ]

    @api.depends("simulation_id.name", "resource_ref", "day_id")
    def _compute_name(self):
        for rec in self:
            name = f"{rec.simulation_id.name} - {rec.resource_ref}"
            if rec.day_id and rec.day_id != "1":
                name = _("%(name)s (day %(day)s)", name=name, day=rec.day_id)
            rec.name = name

    @api.depends("visit_ids")
    def _compute_visit_count(self):
        for rec in self:
            rec.visit_count = len(rec.visit_ids)

    @api.depends("start_datetime", "end_datetime")
    def _compute_total_time(self):
        for rec in self:
            total_time = 0.0
            if rec.start_datetime and rec.end_datetime:
                delta = rec.end_datetime - rec.start_datetime
                total_time = delta.total_seconds() / 3600
            rec.total_time = total_time

    def _get_operational_id(self):
        """Return the login of the mobile user executing the tour."""
        self.ensure_one()
        if self.mobile_login:
            return self.mobile_login
        if self.toursolver_resource_id:
            return self.toursolver_resource_id._get_operational_id()
        return None
