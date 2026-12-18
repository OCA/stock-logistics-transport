# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.upgrade import util


def migrate(cr, version):
    if not version:
        return
    if not util.column_exists(cr, "stock_move", "shipment_advice_id"):
        return
    if util.table_exists(cr, "shipment_advice_legacy_move_plan"):
        return

    cr.execute(
        """
        CREATE TABLE shipment_advice_legacy_move_plan AS
        SELECT shipment_advice_id, id AS move_id
          FROM stock_move
         WHERE shipment_advice_id IS NOT NULL
        """
    )
