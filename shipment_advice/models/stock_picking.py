# Copyright 2021 Camptocamp SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

from odoo import api, fields, models
from odoo.tools import float_round


class StockPicking(models.Model):
    _inherit = "stock.picking"

    planned_shipment_advice_ids = fields.Many2many(
        comodel_name="shipment.advice",
        string="Planned Shipment Advices",
        compute="_compute_planned_shipment_advice_ids",
        search="_search_planned_shipment_advice_ids",
    )
    planned_shipment_advice_count = fields.Integer(
        string="Planned Shipment Advices Count",
        compute="_compute_planned_shipment_advice_ids",
    )

    is_fully_loaded_in_shipment = fields.Boolean(
        string="Is fully loaded in a shipment?",
        compute="_compute_loaded_in_shipment",
    )
    is_partially_loaded_in_shipment = fields.Boolean(
        string="Is partially loaded in a shipment?",
        compute="_compute_loaded_in_shipment",
    )
    loaded_packages_count = fields.Integer(
        "Packages loaded",
        compute="_compute_shipment_loaded_progress",
    )
    total_packages_count = fields.Integer(
        "Total packages",
        compute="_compute_shipment_loaded_progress",
    )
    loaded_move_lines_count = fields.Integer(
        "Bulk lines loaded",
        compute="_compute_shipment_loaded_progress",
    )
    total_move_lines_count = fields.Integer(
        "Total bulk lines",
        compute="_compute_shipment_loaded_progress",
    )
    loaded_packages_progress_f = fields.Float(
        "Packages loaded/total %",
        digits=(3, 2),
        compute="_compute_shipment_loaded_progress",
    )
    loaded_move_lines_progress_f = fields.Float(
        "Bulk lines loaded/total %",
        digits=(3, 2),
        compute="_compute_shipment_loaded_progress",
    )
    loaded_progress_f = fields.Float(
        "Loaded/total %", digits=(3, 2), compute="_compute_shipment_loaded_progress"
    )
    loaded_progress = fields.Char(
        "Loaded/total", compute="_compute_shipment_loaded_progress"
    )
    loaded_packages_progress = fields.Char(
        "Packages loaded/total", compute="_compute_shipment_loaded_progress"
    )
    loaded_move_lines_progress = fields.Char(
        "Bulk lines loaded/total", compute="_compute_shipment_loaded_progress"
    )
    loaded_weight = fields.Float(compute="_compute_shipment_loaded_progress")
    loaded_weight_progress = fields.Char(
        "Weight/total", compute="_compute_shipment_loaded_progress"
    )
    loaded_shipment_advice_ids = fields.Many2many(
        "shipment.advice",
        compute="_compute_loaded_in_shipment",
    )
    loaded_waiting_quantity = fields.Float(
        "Waiting Quantity", compute="_compute_shipment_loaded_progress"
    )

    @api.depends("move_ids.planned_shipment_advice_ids")
    def _compute_planned_shipment_advice_ids(self):
        for picking in self:
            advices = picking.move_ids.planned_shipment_advice_ids
            picking.planned_shipment_advice_ids = advices
            picking.planned_shipment_advice_count = len(advices)

    def _search_planned_shipment_advice_ids(self, operator, value):
        return [("move_ids.planned_shipment_advice_ids", operator, value)]

    @api.depends("move_line_ids.shipment_advice_id")
    def _compute_loaded_in_shipment(self):
        for picking in self:
            # NOTE: Make overloading containers possible,
            # otherwise overloaded container would be marked as partially loaded
            picking.is_fully_loaded_in_shipment = (
                all(
                    line.shipment_advice_id and line.qty_done >= line.reserved_uom_qty
                    for line in picking.move_line_ids
                )
                if picking.move_line_ids
                else False
            )
            picking.is_partially_loaded_in_shipment = (
                not picking.is_fully_loaded_in_shipment
                and any(
                    line.shipment_advice_id and line.qty_done > 0
                    for line in picking.move_line_ids
                )
            )
            picking.loaded_shipment_advice_ids = (
                picking.move_line_ids.shipment_advice_id
            )

    @api.depends("package_level_ids.package_id", "move_line_ids")
    def _compute_shipment_loaded_progress(self):
        for picking in self:
            picking.loaded_packages_count = 0
            picking.loaded_move_lines_count = 0
            picking.loaded_packages_progress_f = 0.0
            picking.loaded_move_lines_progress_f = 0.0
            picking.loaded_progress_f = 0.0
            picking.loaded_packages_progress = ""
            picking.loaded_move_lines_progress = ""
            picking.loaded_weight = 0
            picking.loaded_weight_progress = ""
            picking.total_packages_count = len(picking.package_level_ids.package_id)
            picking.total_move_lines_count = len(picking.move_line_ids_without_package)
            # Packages loading progress
            if picking.total_packages_count:
                picking.loaded_packages_count = len(
                    [
                        pl
                        for pl in picking.package_level_ids
                        if pl.shipment_advice_id and pl.is_done
                    ]
                )
                picking.loaded_packages_progress_f = (
                    picking.loaded_packages_count / picking.total_packages_count
                )
                picking.loaded_packages_progress = (
                    f"{picking.loaded_packages_count} / {picking.total_packages_count}"
                )
            # Lines loading progress
            if picking.total_move_lines_count:
                picking.loaded_move_lines_count = len(
                    [
                        ml
                        for ml in picking.move_line_ids_without_package
                        if ml.shipment_advice_id and ml.qty_done > 0
                    ]
                )
                picking.loaded_move_lines_progress_f = (
                    picking.loaded_move_lines_count / picking.total_move_lines_count
                )
                picking.loaded_move_lines_progress = (
                    f"{picking.loaded_move_lines_count} "
                    f"/ {picking.total_move_lines_count}"
                )
            # Weight/total
            if picking.shipping_weight:
                # FIXME: not sure how to get the weight of bulk line?
                picking.loaded_weight = sum(
                    ml.result_package_id.shipping_weight or ml.move_id.weight
                    for ml in picking.move_line_ids_without_package
                    if ml.shipment_advice_id and ml.qty_done > 0
                ) + sum(
                    pl.package_id.shipping_weight
                    for pl in picking.package_level_ids
                    if pl.shipment_advice_id and pl.is_done
                )
                total_weight = float_round(
                    picking.shipping_weight,
                    precision_rounding=0.01,
                )
                picking.loaded_weight_progress = (
                    f"{picking.loaded_weight} / {total_weight}"
                )
            waiting_moves = picking.move_ids.filtered(
                lambda ml: ml.state not in ["done", "cancel"]
            )
            picking.loaded_waiting_quantity = sum(
                waiting_moves.mapped("product_qty")
            ) - sum(waiting_moves.mapped("reserved_availability"))
            # Overall progress based on the operation type
            if picking.picking_type_id.show_entire_packs:
                picking.loaded_progress_f = picking.loaded_packages_progress_f
                picking.loaded_progress = picking.loaded_packages_progress
            else:
                picking.loaded_progress_f = picking.loaded_move_lines_progress_f
                picking.loaded_progress = picking.loaded_move_lines_progress

    def button_plan_in_shipment(self):
        action_xmlid = "shipment_advice.wizard_plan_shipment_picking_action"
        action = self.env["ir.actions.act_window"]._for_xml_id(action_xmlid)
        action["context"] = {"active_model": self._name, "active_ids": self.ids}
        return action

    def button_unplan_in_shipment(self):
        action_xmlid = "shipment_advice.wizard_unplan_shipment_picking_action"
        action = self.env["ir.actions.act_window"]._for_xml_id(action_xmlid)
        action["context"] = {"active_model": self._name, "active_ids": self.ids}
        return action

    def button_load_in_shipment(self):
        action_xmlid = "shipment_advice.wizard_load_shipment_picking_action"
        action = self.env["ir.actions.act_window"]._for_xml_id(action_xmlid)
        action["context"] = {"active_model": self._name, "active_ids": self.ids}
        return action

    def button_unload_from_shipment(self):
        action_xmlid = "shipment_advice.wizard_unload_shipment_picking_action"
        action = self.env["ir.actions.act_window"]._for_xml_id(action_xmlid)
        action["context"] = {"active_model": self._name, "active_ids": self.ids}
        return action

    def action_view_planned_shipment_advices(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "shipment_advice.shipment_advice_action"
        )
        advices = self.planned_shipment_advice_ids
        if len(advices) == 1:
            action["views"] = [(False, "form")]
            action["res_id"] = advices.id
        else:
            action["domain"] = [("id", "in", advices.ids)]
            action["views"] = [x for x in action["views"] if x[1] != "calendar"]
        return action

    def _plan_in_shipment(self, shipment_advice):
        """Plan the whole transfers content into the given shipment advice."""
        self.move_ids._plan_in_shipment(shipment_advice)

    def _load_in_shipment(self, shipment_advice):
        """Load the whole transfers content into the given shipment advice."""
        self.package_level_ids._load_in_shipment(shipment_advice)
        self.move_line_ids._load_in_shipment(shipment_advice)

    def _unload_from_shipment(self):
        """Unload the whole transfers content from their related shipment advice."""
        self.package_level_ids._unload_from_shipment()
        self.move_line_ids._unload_from_shipment()

    def _create_backorder(self):
        backorders = super()._create_backorder()
        for backorder in backorders:
            original_picking = backorder.backorder_id
            current_shipment_advice = (
                original_picking.planned_shipment_advice_ids.filtered(
                    lambda sa: sa.state in ("in_progress", "in_process")
                )[:1]
            )
            other_shipment_advices = (
                original_picking.planned_shipment_advice_ids - current_shipment_advice
            )
            if not current_shipment_advice or not other_shipment_advices:
                continue

            backorder.move_ids._unplan_from_shipment(current_shipment_advice)
            backorder.move_ids._plan_in_shipment(other_shipment_advices)
            original_picking.move_ids._unplan_from_shipment(other_shipment_advices)

        return backorders
