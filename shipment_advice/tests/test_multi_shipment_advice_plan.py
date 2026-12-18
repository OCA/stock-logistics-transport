# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
from odoo.exceptions import UserError

from .common import Common


class TestMultiShipmentAdvicePlan(Common):
    def test_plan_same_picking_and_move_on_multiple_advices(self):
        picking = self.move_product_out1.picking_id
        sa1 = self.shipment_advice_out
        sa2 = self.env["shipment.advice"].create({"shipment_type": "outgoing"})

        self.plan_records_in_shipment(sa1, picking)
        self.plan_records_in_shipment(sa2, picking)

        self.assertIn(self.move_product_out1, sa1.planned_move_ids)
        self.assertIn(self.move_product_out1, sa2.planned_move_ids)

        # Unplanning from sa1 must leave sa2 intact
        sa1.action_unplan_moves(self.move_product_out1)
        self.assertNotIn(self.move_product_out1, sa1.planned_move_ids)
        self.assertIn(self.move_product_out1, sa2.planned_move_ids)

    def test_backorder_transfers_open_advice_plan_and_keeps_traceability(self):
        picking = self.move_product_in1.picking_id
        move = self.move_product_in1
        move.product_uom_qty = 10.0

        sa1 = self.shipment_advice_in
        sa2 = self.env["shipment.advice"].create({"shipment_type": "incoming"})

        self.plan_records_in_shipment(sa1, picking)
        self.plan_records_in_shipment(sa2, picking)

        # Receive 4 units on sa1
        self.progress_shipment_advice(sa1)
        move.move_line_ids.write({"qty_done": 4.0, "shipment_advice_id": sa1.id})
        sa1.action_done()

        # sa1 retains the done move (4 units) for historical traceability
        self.assertEqual(sa1.planned_move_ids, picking.move_ids)
        self.assertEqual(move.state, "done")
        self.assertEqual(move.product_uom_qty, 4.0)

        # sa2 automatically follows the split backorder move (6 units)
        backorder = picking.backorder_ids
        self.assertTrue(backorder)
        self.assertEqual(sa2.planned_move_ids, backorder.move_ids)

    def test_incoming_concurrent_reception_blocked(self):
        picking = self.move_product_in1.picking_id
        sa1 = self.shipment_advice_in
        sa2 = self.env["shipment.advice"].create({"shipment_type": "incoming"})

        self.plan_records_in_shipment(sa1, picking)
        self.plan_records_in_shipment(sa2, picking)

        self.progress_shipment_advice(sa1)
        with self.assertRaises(UserError):
            self.progress_shipment_advice(sa2)
