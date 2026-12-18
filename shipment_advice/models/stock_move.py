# Copyright 2021 Camptocamp SA
# Copyright 2024 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
from odoo import api, fields, models


class StockMove(models.Model):
    _inherit = "stock.move"

    shipment_advice_plan_ids = fields.One2many(
        comodel_name="shipment.advice.plan",
        inverse_name="move_id",
        string="Shipment Advice Plans",
    )
    planned_shipment_advice_ids = fields.Many2many(
        comodel_name="shipment.advice",
        string="Planned Shipment Advices",
        compute="_compute_planned_shipment_advice_ids",
        store=True,
    )

    @api.depends("shipment_advice_plan_ids.shipment_advice_id")
    def _compute_planned_shipment_advice_ids(self):
        for move in self:
            move.planned_shipment_advice_ids = (
                move.shipment_advice_plan_ids.shipment_advice_id
            )

    def _plan_in_shipment(self, shipment_advice):
        existing_move_ids = set(
            self.env["shipment.advice.plan"]
            .search(
                [
                    ("shipment_advice_id", "=", shipment_advice.id),
                    ("move_id", "in", self.ids),
                ]
            )
            .move_id.ids
        )
        plans_to_create = [
            {"shipment_advice_id": shipment_advice.id, "move_id": move.id}
            for move in self
            if move.id not in existing_move_ids
        ]
        if plans_to_create:
            self.env["shipment.advice.plan"].create(plans_to_create)

    def _unplan_from_shipment(self, shipment_advice=None):
        domain = [("move_id", "in", self.ids)]
        if shipment_advice:
            domain.append(("shipment_advice_id", "=", shipment_advice.id))
        if plans := self.env["shipment.advice.plan"].search(domain):
            plans.unlink()

    def _prepare_merge_moves_distinct_fields(self):
        res = super()._prepare_merge_moves_distinct_fields()
        res.append("planned_shipment_advice_ids")
        return res

    def _action_done(self, cancel_backorder=False):
        res = super()._action_done(cancel_backorder=cancel_backorder)
        res.planned_shipment_advice_ids.auto_close_incoming_shipment_advices()
        return res

    def _action_cancel(self):
        res = super()._action_cancel()
        self.planned_shipment_advice_ids.auto_close_incoming_shipment_advices()
        return res
