# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.osv.expression import AND, OR


class StockPicking(models.Model):
    _inherit = "stock.picking"

    toursolver_task_id = fields.Many2one(
        comodel_name="toursolver.task", readonly=True, copy=False
    )
    toursolver_visit_ids = fields.Many2many(
        comodel_name="toursolver.visit",
        relation="toursolver_visit_stock_picking_rel",
        column1="picking_id",
        column2="visit_id",
        string="TourSolver Visits",
        readonly=True,
        copy=False,
    )
    toursolver_visit_count = fields.Integer(
        string="TourSolver Visit Count", compute="_compute_toursolver_visit_count"
    )

    @api.depends("toursolver_visit_ids")
    def _compute_toursolver_visit_count(self):
        for rec in self:
            rec.toursolver_visit_count = len(rec.toursolver_visit_ids)

    def action_view_toursolver_visits(self):
        """Show the visits of the picking.

        A picking is usually delivered by one visit, but it may be planned in
        several tours (e.g. planned again, or delivered in several times).
        """
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "shipment_advice_planner_toursolver.toursolver_visit_action"
        )
        action["domain"] = [("id", "in", self.toursolver_visit_ids.ids)]
        if len(self.toursolver_visit_ids) == 1:
            action.update(
                {
                    "view_mode": "form",
                    "views": [],
                    "res_id": self.toursolver_visit_ids.id,
                }
            )
        return action

    @api.model
    def _get_compute_picking_to_plan_ids_depends(self):
        return super()._get_compute_picking_to_plan_ids_depends() + [
            "toursolver_task_id",
            "toursolver_task_id.state",
        ]

    def _compute_can_be_planned_in_shipment_advice(self):
        res = super()._compute_can_be_planned_in_shipment_advice()
        for rec in self:
            rec.can_be_planned_in_shipment_advice = (
                rec.can_be_planned_in_shipment_advice
                and (
                    not rec.toursolver_task_id
                    or rec.toursolver_task_id.state not in ("draft", "in_progress")
                )
            )
        return res

    def _search_can_be_planned_in_shipment_advice(self, operator, value):
        domain = super()._search_can_be_planned_in_shipment_advice(operator, value)
        if (operator == "=" and value) or (operator == "!=" and not value):
            extra_domain = [
                "|",
                ("toursolver_task_id", "=", False),
                ("toursolver_task_id.state", "not in", ("draft", "in_progress")),
            ]
            return AND([domain, extra_domain])
        extra_domain = [
            ("toursolver_task_id", "!=", False),
            ("toursolver_task_id.state", "in", ("draft", "in_progress")),
        ]
        return OR([domain, extra_domain])
