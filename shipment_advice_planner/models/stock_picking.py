# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    can_be_planned_in_shipment_advice = fields.Boolean(
        compute="_compute_can_be_planned_in_shipment_advice",
        search="_search_can_be_planned_in_shipment_advice",
    )

    @api.model
    def _get_compute_picking_to_plan_ids_depends(self):
        return [
            "planned_shipment_advice_ids",
            "planned_shipment_advice_ids.state",
            "state",
            "picking_type_code",
        ]

    @api.depends(lambda m: m._get_compute_picking_to_plan_ids_depends())
    def _compute_can_be_planned_in_shipment_advice(self):
        for rec in self:
            rec.can_be_planned_in_shipment_advice = (
                all(sa.state == "error" for sa in rec.planned_shipment_advice_ids)
                and rec.state == "assigned"
                and rec.picking_type_code in ("outgoing", "incoming")
            )

    def _search_can_be_planned_in_shipment_advice(self, operator, value):
        planned_moves = self.env["stock.move"]._search(
            [
                ("picking_id.state", "=", "assigned"),
                ("picking_id.picking_type_code", "in", ("outgoing", "incoming")),
                ("shipment_advice_plan_ids.shipment_advice_id.state", "!=", "error"),
            ]
        )
        if (operator == "=" and value) or (operator == "!=" and not value):
            return [
                ("state", "=", "assigned"),
                ("picking_type_code", "in", ("outgoing", "incoming")),
                ("move_ids", "not in", planned_moves),
            ]
        return [
            "|",
            "|",
            ("state", "!=", "assigned"),
            ("picking_type_code", "not in", ("outgoing", "incoming")),
            ("move_ids", "in", planned_moves),
        ]
