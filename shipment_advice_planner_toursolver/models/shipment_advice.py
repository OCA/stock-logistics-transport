# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class ShipmentAdvice(models.Model):

    _inherit = "shipment.advice"

    toursolver_resource_id = fields.Many2one(
        comodel_name="toursolver.resource",
        string="Toursolver Resource",
        readonly=True,
        states={"draft": [("readonly", False)]},
    )
    toursolver_task_id = fields.Many2one(
        comodel_name="toursolver.task",
        string="Toursolver Task",
        readonly=True,
        help="Reference to the optimization request sent to Toursolver",
    )
    toursolver_tour_id = fields.Many2one(
        comodel_name="toursolver.tour",
        string="Toursolver Tour",
        readonly=True,
        ondelete="set null",
        copy=False,
        help="Tour of the TourSolver simulation executed by this shipment advice",
    )
    toursolver_simulation_id = fields.Many2one(
        comodel_name="toursolver.simulation",
        string="Toursolver Simulation",
        related="toursolver_tour_id.simulation_id",
    )
    # Toursolver stats
    toursolver_nbr_tours = fields.Integer(
        string="Number of Tours", compute="_compute_toursolver_stats", store=True
    )
    toursolver_nbr_visits = fields.Integer(
        string="Number of visits",
        compute="_compute_toursolver_stats",
        store=True,
        help="Number of delivery stops in the tours",
    )
    toursolver_delivery_cost = fields.Float(
        compute="_compute_toursolver_stats", store=True
    )
    toursolver_additional_cost = fields.Float(
        compute="_compute_toursolver_stats", store=True
    )
    toursolver_total_cost = fields.Float(
        compute="_compute_toursolver_stats", store=True
    )
    toursolver_travel_distance = fields.Float(
        compute="_compute_toursolver_stats",
        store=True,
        help="Distance to travel for the delivery in Km",
    )
    toursolver_travel_distance_uom = fields.Many2one(
        "uom.uom",
        string="Distance UoM",
        default=lambda d: d.env.ref("uom.product_uom_km").id,
        readonly=True,
    )
    toursolver_travel_distance_uom_name = fields.Char(
        string="Distance unit of measure label",
        related="toursolver_travel_distance_uom.name",
        readonly=True,
    )

    toursolver_travel_duration = fields.Float(
        compute="_compute_toursolver_stats",
        store=True,
        help="Driving time for the travel, excluding the time spent at each stop",
    )
    toursolver_travel_start_dt = fields.Datetime(
        string="Travel Start Time", compute="_compute_toursolver_stats", store=True
    )
    toursolver_travel_end_dt = fields.Datetime(
        string="Travel End Time", compute="_compute_toursolver_stats", store=True
    )
    toursolver_travel_total_time = fields.Float(
        compute="_compute_toursolver_stats",
        store=True,
        help="Total time for the travel, including the time spent at each stop and "
        "reloading time",
    )
    is_create_toursolver_task_allowed = fields.Boolean(
        compute="_compute_is_create_toursolver_task_allowed"
    )
    toursolver_operational_planning_export_date = fields.Datetime(
        related="toursolver_task_id.operational_planning_export_date",
        string="Exported to Mobile App On",
    )
    toursolver_sent_picking_ids = fields.Many2many(
        comodel_name="stock.picking",
        relation="shipment_advice_toursolver_sent_picking_rel",
        column1="shipment_advice_id",
        column2="picking_id",
        string="Pickings Sent to TourSolver",
        readonly=True,
        copy=False,
        help="Pickings added to the TourSolver simulation which are not yet "
        "planned in the tour.",
    )
    toursolver_picking_to_send_ids = fields.Many2many(
        comodel_name="stock.picking",
        compute="_compute_toursolver_picking_diff",
        string="Pickings to Send to TourSolver",
        help="Pickings planned in the shipment advice but unknown in TourSolver.",
    )
    toursolver_picking_removed_ids = fields.Many2many(
        comodel_name="stock.picking",
        compute="_compute_toursolver_picking_diff",
        string="Pickings Removed from the Shipment",
        help="Pickings visited by the tour but no longer planned in the shipment "
        "advice.",
    )
    toursolver_sync_warning = fields.Text(
        compute="_compute_toursolver_picking_diff",
        help="Differences between the shipment advice and its TourSolver tour.",
    )

    @api.depends("state", "toursolver_task_id.state")
    def _compute_is_create_toursolver_task_allowed(self):
        for rec in self:
            rec.is_create_toursolver_task_allowed = rec.state in (
                "draft",
                "confirmed",
            ) and rec.toursolver_task_id.state not in ("draft", "in_progress")

    @api.depends(
        "planned_picking_ids",
        "toursolver_tour_id.visit_ids.picking_ids",
        "toursolver_task_id.picking_ids",
        "toursolver_sent_picking_ids",
        "toursolver_task_id.toursolver_error_message",
    )
    def _compute_toursolver_picking_diff(self):
        for rec in self:
            planned = rec.planned_picking_ids
            tour_pickings = rec.toursolver_tour_id.visit_ids.picking_ids
            task_pickings = rec.toursolver_task_id.picking_ids
            pending = rec.toursolver_sent_picking_ids
            if not rec.toursolver_tour_id:
                planned = tour_pickings = task_pickings = planned.browse()
            rec.toursolver_picking_to_send_ids = (
                planned - tour_pickings - task_pickings - pending
            ).filtered("partner_id")
            rec.toursolver_picking_removed_ids = tour_pickings - planned
            rec.toursolver_sync_warning = rec._get_toursolver_sync_warning()

    def _get_toursolver_sync_warning(self):
        self.ensure_one()
        if not self.toursolver_tour_id:
            return False
        messages = []
        task = self.toursolver_task_id
        removed = self.toursolver_picking_removed_ids
        stops_to_remove = self.toursolver_tour_id.visit_ids.filtered(
            lambda v: v.picking_ids and not v.picking_ids - removed
        )
        if stops_to_remove:
            message = _(
                "The following stops have no more transfer to handle: %(stops)s. "
                "Either remove them from the tour into TourSolver and push the "
                "simulation to Odoo, or optimize the shipment advice again.",
                stops=", ".join(
                    f"{v.partner_id.display_name} ({v.operation_type})"
                    for v in stops_to_remove
                ),
            )
            if task.operational_planning_export_date:
                message += " " + _(
                    "The tour has already been exported to the mobile app: "
                    "don't forget to export it again."
                )
            messages.append(message)
        if self.toursolver_picking_to_send_ids:
            messages.append(
                _(
                    "The following transfers are not known by TourSolver: "
                    "%(pickings)s. Send them to TourSolver and plan them into "
                    "the TourSolver UI, or optimize the shipment advice again.",
                    pickings=", ".join(
                        self.toursolver_picking_to_send_ids.mapped("name")
                    ),
                )
            )
        if self.toursolver_sent_picking_ids:
            messages.append(
                _(
                    "The following transfers have been sent to TourSolver but "
                    "are not yet planned in the tour: %(pickings)s. Plan them "
                    "into the TourSolver UI and push the simulation to Odoo.",
                    pickings=", ".join(self.toursolver_sent_picking_ids.mapped("name")),
                )
            )
        if task.state == "done" and task.toursolver_error_message:
            messages.append(task.toursolver_error_message)
        return "\n".join(messages) or False

    def create_toursolver_task(self):
        """Optimize the shipment advice with TourSolver.

        If the shipment advice was already optimized, a new optimization is
        launched for the pickings currently planned.
        """
        self.ensure_one()
        if not self.is_create_toursolver_task_allowed:
            raise UserError(_("You can't recreate the toursolver task."))
        self.partner_sorting_enabled = True
        self.toursolver_sent_picking_ids = False
        task_model = self.env["toursolver.task"]
        backend = task_model._get_default_toursolver_backend()
        task_model.sudo().create(
            {
                "shipment_advice_ids": [Command.set(self.ids)],
                "toursolver_backend_id": backend.id,
                "warehouse_id": self.warehouse_id.id,
                "dock_id": self.dock_id.id,
                "picking_ids": [Command.set(self.planned_picking_ids.ids)],
                "delivery_resource_ids": [Command.set(self.toursolver_resource_id.ids)],
            }
        )

    @api.depends(
        "toursolver_tour_id.visit_count",
        "toursolver_tour_id.delivery_cost",
        "toursolver_tour_id.additional_cost",
        "toursolver_tour_id.total_cost",
        "toursolver_tour_id.travel_distance",
        "toursolver_tour_id.travel_duration",
        "toursolver_tour_id.start_datetime",
        "toursolver_tour_id.end_datetime",
        "toursolver_tour_id.total_time",
    )
    def _compute_toursolver_stats(self):
        for record in self:
            tour = record.toursolver_tour_id
            record.update(
                {
                    "toursolver_nbr_tours": len(tour),
                    "toursolver_nbr_visits": tour.visit_count,
                    "toursolver_delivery_cost": tour.delivery_cost,
                    "toursolver_additional_cost": tour.additional_cost,
                    "toursolver_total_cost": tour.total_cost,
                    "toursolver_travel_distance": tour.travel_distance,
                    "toursolver_travel_duration": tour.travel_duration,
                    "toursolver_travel_start_dt": tour.start_datetime,
                    "toursolver_travel_end_dt": tour.end_datetime,
                    "toursolver_travel_total_time": tour.total_time,
                }
            )

    def _toursolver_apply_tour_sequence(self):
        """Sort the planned partners according to the visits of the tour."""
        for shipment in self:
            tour = shipment.toursolver_tour_id
            if not tour:
                continue
            shipment.toursolver_sent_picking_ids -= tour.visit_ids.picking_ids
            shipment.partner_sorting_enabled = True
            planned_orders = shipment.planned_partner_order_ids
            for visit in tour.visit_ids:
                planned = planned_orders.filtered(
                    lambda plo, v=visit: plo.partner_id == v.partner_id
                    and plo.operation_type == v.operation_type
                )
                planned.write({"sequence": visit.sequence})

    # Changes of the planned pickings after the optimization

    def _toursolver_check_tour(self):
        self.ensure_one()
        task = self.toursolver_task_id
        if not self.toursolver_tour_id or task.state != "done":
            raise UserError(
                _(
                    "The shipment advice %(shipment)s is not planned by a completed "
                    "TourSolver optimization.",
                    shipment=self.display_name,
                )
            )

    def action_toursolver_send_pickings(self):
        """Send the pickings added to the shipment advice to TourSolver.

        A picking of a partner already visited by the tour for the same
        operation is added to the existing visit. Other pickings are added as
        unplanned orders to the simulation: they must then be planned through
        the TourSolver UI and the simulation synchronized again.
        """
        for rec in self:
            rec._toursolver_send_pickings(rec.toursolver_picking_to_send_ids)

    def _toursolver_send_pickings(self, pickings):
        self.ensure_one()
        self._toursolver_check_tour()
        if not pickings:
            return
        task = self.toursolver_task_id
        tour = self.toursolver_tour_id
        simulation = tour.simulation_id
        visits_by_stop_id = {v.stop_id: v for v in simulation.visit_ids}
        new_orders = []
        for order in task._get_orders(pickings):
            visit = visits_by_stop_id.get(order.id)
            if visit and visit.tour_id != tour:
                raise UserError(
                    _(
                        "%(partner)s (%(operation)s) is already visited by "
                        "another tour: %(tour)s.",
                        partner=order.partner.display_name,
                        operation=order.operation_type,
                        tour=visit.tour_id.display_name,
                    )
                )
            if visit:
                visit.sudo().picking_ids |= order.pickings
                continue
            new_orders.append(task._prepare_request_order(order))
            self.toursolver_sent_picking_ids |= order.pickings
        task.sudo().picking_ids |= pickings
        if new_orders:
            task.toursolver_backend_id._api_add_visits(
                simulation.toursolver_id or task.task_id,
                new_orders,
                language=self.env.user.lang,
            )
        self._toursolver_apply_tour_sequence()

    def action_toursolver_sync(self):
        """Read the simulation from TourSolver to apply the changes made in its UI."""
        for rec in self:
            rec._toursolver_check_tour()
            rec.toursolver_task_id._resync_simulation()

    def action_toursolver_export_operational_planning(self):
        """Export the optimization of the shipment advices to the mobile app.

        The whole optimization is exported: it includes the tours of all the
        shipment advices planned by the same optimization.
        """
        for rec in self:
            rec.toursolver_task_id._export_to_operational_planning()
