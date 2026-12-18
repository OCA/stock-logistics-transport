# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
from odoo import fields, models


class ShipmentAdvicePlan(models.Model):
    _name = "shipment.advice.plan"
    _description = "Shipment Advice Planned Move"

    shipment_advice_id = fields.Many2one(
        comodel_name="shipment.advice",
        string="Shipment Advice",
        required=True,
        ondelete="cascade",
        index=True,
    )
    move_id = fields.Many2one(
        comodel_name="stock.move",
        string="Stock Move",
        required=True,
        ondelete="cascade",
        check_company=True,
        index=True,
    )

    _sql_constraints = [
        (
            "shipment_advice_move_uniq",
            "UNIQUE(shipment_advice_id, move_id)",
            "A stock move can only be planned once per shipment advice.",
        ),
    ]
