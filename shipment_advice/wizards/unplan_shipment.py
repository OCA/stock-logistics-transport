# Copyright 2021 Camptocamp SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class WizardUnplanShipment(models.TransientModel):
    _name = "wizard.unplan.shipment"
    _description = "Unplan shipment"

    picking_ids = fields.Many2many(
        comodel_name="stock.picking",
        string="Transfers to unplan",
    )
    move_ids = fields.Many2many(
        comodel_name="stock.move",
        string="Moves to unplan",
    )
    available_shipment_advice_ids = fields.Many2many(
        comodel_name="shipment.advice",
        compute="_compute_available_shipment_advice_ids",
    )
    shipment_advice_id = fields.Many2one(
        comodel_name="shipment.advice",
        string="Shipment Advice",
        required=True,
        domain="[('id', 'in', available_shipment_advice_ids)]",
    )
    warning = fields.Char(readonly=True)

    @api.depends(
        "picking_ids.move_ids.planned_shipment_advice_ids",
        "move_ids.planned_shipment_advice_ids",
    )
    def _compute_available_shipment_advice_ids(self):
        for wiz in self:
            moves = wiz.picking_ids.move_ids | wiz.move_ids
            wiz.available_shipment_advice_ids = (
                moves.planned_shipment_advice_ids.filtered(
                    lambda sa: sa.state in ("draft", "confirmed")
                )
            )

    @api.model
    def default_get(self, fields_list):
        """'default_get' method overloaded."""
        res = super().default_get(fields_list)
        active_model = self.env.context.get("active_model")
        active_ids = self.env.context.get("active_ids")
        if not active_ids:
            raise UserError(
                _("Please select at least one record to unplan from shipment.")
            )
        if active_model == "stock.picking" and active_ids:
            res = self._default_get_from_stock_picking(res, active_ids)
        if active_model == "stock.move" and active_ids:
            res = self._default_get_from_stock_move(res, active_ids)

        # Prefill shipment_advice_id when not explicitly passed (keeps create({}) working)
        if not res.get("shipment_advice_id"):
            moves = self.env["stock.move"]
            if res.get("picking_ids"):
                picking_ids = res["picking_ids"][0][2]
                moves |= self.env["stock.picking"].browse(picking_ids).move_ids
            if res.get("move_ids"):
                move_ids = res["move_ids"][0][2]
                moves |= self.env["stock.move"].browse(move_ids)
            unplannable_advices = moves.planned_shipment_advice_ids.filtered(
                lambda sa: sa.state in ("draft", "confirmed")
            )
            if unplannable_advices:
                res["shipment_advice_id"] = unplannable_advices[0].id
        return res

    @api.model
    def _default_get_from_stock_picking(self, res, ids):
        pickings = self.env["stock.picking"].browse(ids)
        # Keep transfers not canceled/done having at least one draft/confirmed planned advice
        pickings_to_keep = pickings.filtered(
            lambda o: (
                o.state not in ("cancel", "done")
                and o.picking_type_code in ("incoming", "outgoing")
                and any(
                    sa.state in ("draft", "confirmed")
                    for sa in o.move_ids.planned_shipment_advice_ids
                )
            )
        )
        res["picking_ids"] = [Command.set(pickings_to_keep.ids)]
        if not pickings_to_keep:
            res["warning"] = _(
                "No transfer to unplan among selected ones (already done or "
                "not related to a shipment)."
            )
        elif pickings != pickings_to_keep:
            res["warning"] = _(
                "Transfers to include have been updated, keeping only those "
                "still in progress and related to a shipment."
            )
        return res

    @api.model
    def _default_get_from_stock_move(self, res, ids):
        moves = self.env["stock.move"].browse(ids)
        # Keep moves not canceled/done and not linked to a package level itself linked
        # to other moves (we want to unplan the package as a whole, not a part of it)
        moves_to_keep = self.env["stock.move"]
        for move in moves:
            other_moves = (
                move.move_line_ids.package_level_id.move_line_ids.move_id
                + move.package_level_id.move_ids
            ) - moves
            if other_moves:
                continue
            moves_to_keep |= move
        moves_to_keep = moves_to_keep.filtered(
            lambda m: (
                m.state not in ("cancel", "done")
                and any(
                    sa.state in ("draft", "confirmed")
                    for sa in m.planned_shipment_advice_ids
                )
            )
        )
        res["move_ids"] = [Command.set(moves_to_keep.ids)]
        if not moves_to_keep:
            res["warning"] = _(
                "No move to unplan among selected ones (already done, "
                "linked to other moves through a package, or not related "
                "to a shipment)."
            )
        elif moves != moves_to_keep:
            res["warning"] = _(
                "Moves to include have been updated, keeping only those "
                "still in progress and related to a shipment."
            )
        return res

    def action_unplan(self):
        """Unplan the selected records from the selected shipment."""
        self.ensure_one()
        self.picking_ids.move_ids._unplan_from_shipment(self.shipment_advice_id)
        self.move_ids._unplan_from_shipment(self.shipment_advice_id)
        return True
